import assert from 'node:assert/strict';
import { test } from 'node:test';
import { decimalInput, displayDecimal, registeredModels, loadUsage, accuracyLabel, usageErrors } from '../src/usageBilling.ts';

test('decimal input preserves precision and accepts localized input within API limits', () => {
  for (const [input, expected] of [[' 0001,000000000001 ', '1.000000000001'], ['0','0'], ['1000000000000.000000000000','1000000000000.000000000000']]) assert.equal(decimalInput(input), expected);
  for (const input of ['', '-1','NaN','Infinity','1e3','1.0000000000001','1000000000000.000000000001','1000000000001','1,2,3','1 000', '.1']) assert.throws(() => decimalInput(input));
});
test('display preserves negative, zero, unknown and marks truncation', () => {
  assert.equal(displayDecimal(null), 'Нет данных');
  assert.equal(displayDecimal('0'), '0');
  assert.equal(displayDecimal('-0.000000000001'), '-0,000000000001');
  assert.equal(displayDecimal('1.1234567890129'), '≈ 1,123456789012');
  assert.equal(displayDecimal('1E-15'), '≈ 0');
  assert.equal(displayDecimal('1E-12'), '0,000000000001');
  assert.equal(displayDecimal('-2.5E+2'), '-250');
  assert.equal(new Set(Object.values(accuracyLabel)).size, 3);
  assert.ok(usageErrors.balance_not_configured);
});
test('entry refresh reads existing registry and cached catalogs only; never migrates or probes', async () => {
  const registry = {providers:[{id:'p',revision:2,model_id:'configured'}],routes:[{provider_id:'p',model_id:'active'}],checks:[{provider_id:'p',model_id:'checked'}]};
  const usage = { accounts: [], coefficients: [], groups: [], adjustments: [], tts_accounting:'not_supported' };
  const calls = [];
  const result = await loadUsage(async (command, args) => {
    calls.push([command,args]);
    if(command === 'ai_registry_get') return registry;
    if(command === 'ai_usage_get') return usage;
    assert.equal(command,'ai_manage');
    assert.deepEqual(args,{action:{op:'cached_catalog',provider_id:'p',revision:2}});
    return {status:'ok',models:['cached','active']};
  });
  assert.equal(calls.length,3); assert.equal(result.usage,usage);
  assert.deepEqual(registeredModels(registry,'p',result.catalogs.p),['active','cached','checked','configured']);
});
test('fresh empty profile and cache failure do not invent balances or models', async () => {
  const registry = { providers:[],routes:[],checks:[] };
  const result = await loadUsage(async c => c === 'ai_registry_get' ? registry : {accounts:[],groups:[]});
  assert.deepEqual(result.catalogs,{}); assert.deepEqual(result.usage.accounts,[]);
  await assert.rejects(loadUsage(async c => c === 'ai_registry_get' ? {...registry,providers:[{id:'p',revision:1}]} : c === 'ai_manage' ? {status:'configuration_changed'} : {}));
});

test('correction, top-up and coefficient send only decimal strings through narrow commands', async () => {
  const {usageAction,configureUsage} = await import('../src/usageBilling.ts');
  for (const op of ['balance','top_up','coefficient']) {
    const action = usageAction(op,'p','m','0,000000000001',['m']);
    const expected = {op,provider_id:'p',value:'0.000000000001',...(op === 'coefficient' ? {model_id:'m'} : {})};
    assert.deepEqual(action,expected);
    const calls = [];
    const snapshot = { accounts:[{provider_id:'p',calculated_balance:'-2',accuracy:'unknown'}], groups:[{accuracy:'exact',cost:'1'}, {accuracy:'estimated',cost:'0.1'}, {accuracy:'unknown',cost:null}] };
    const result = await configureUsage(async (c,args) => { calls.push([c,args]); return c === 'ai_usage_configure' ? {status:'ok'} : snapshot; },action);
    assert.deepEqual(calls,[['ai_usage_configure',{action:expected}],['ai_usage_get',undefined]]);
    assert.equal(result.usage,snapshot); assert.equal(result.usage.groups[2].cost,null);
  }
  assert.throws(() => usageAction('coefficient','p','missing','1',['m']));
  assert.throws(() => usageAction('balance','','','1',[]));
  const calls = [];
  const result = await configureUsage(async c => {calls.push(c); return {status:'balance_not_configured'};},usageAction('top_up','p','','1',[]));
  assert.equal(result.status,'balance_not_configured'); assert.deepEqual(calls,['ai_usage_configure']);
});
import { voiceAction, configureUsage } from '../src/usageBilling.ts';
test('voice configuration preserves typed units and isolated domain through existing IPC', async () => {
  const a = voiceAction('coefficient','existing','model','0,000000000001',['model'],'credits','billed_character');
  assert.deepEqual(a,{op:'coefficient',provider_id:'existing',model_id:'model',value:'0.000000000001',domain:'voice',unit:'credits',basis:'billed_character'});
  for(const [unit,basis] of [['','sent_character'],['tokens','sent_character'],['credits','tokens']]) assert.throws(() => voiceAction('balance','existing','','1',[],unit,basis));
  assert.throws(() => voiceAction('coefficient','existing','unknown','1',['model'],'credits','sent_character'));
  const calls=[];
  const snapshot={voice:{accounts:[{unit:'credits',calculated_balance:'-1',accuracy:'unknown'}],groups:[]},accounts:[]};
  const result=await configureUsage(async(c,args)=>{calls.push([c,args]);return c==='ai_usage_configure'?{status:'ok'}:snapshot;},a);
  assert.deepEqual(calls,[['ai_usage_configure',{action:a}],['ai_usage_get',undefined]]);
  assert.equal(result.usage,snapshot);
});
