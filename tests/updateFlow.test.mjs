import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installVerifiedUpdate } from '../src/updateFlow.ts';

test('installer follows verified download, second idle check and service shutdown', async () => {
 const calls=[];
 await installVerifiedUpdate({assertIdle:()=>calls.push('idle'),assertDiscordStopped:async()=>calls.push('discord'),download:async()=>calls.push('verified'),shutdown:async()=>calls.push('shutdown'),install:async()=>calls.push('install')});
 assert.deepEqual(calls,['idle','discord','verified','idle','discord','shutdown','install']);
});
for (const failure of ['speech','discord','signature','new-speech','new-discord','shutdown']) {
 test(`failure ${failure} never launches installer`, async () => {
  let checks=0, botChecks=0, stopped=false, installed=false;
  await assert.rejects(installVerifiedUpdate({
   assertIdle:()=>{checks++;if(failure==='speech'||failure==='new-speech'&&checks===2)throw Error('busy');},
   assertDiscordStopped:async()=>{botChecks++;if(failure==='discord'||failure==='new-discord'&&botChecks===2)throw Error('running');},
   download:async()=>{if(failure==='signature')throw Error('invalid signature/version');},
   shutdown:async()=>{if(failure==='shutdown')throw Error('shutdown');stopped=true;},
   install:async()=>{installed=true;},
  }));
  assert.equal(installed,false);assert.equal(stopped,false);
 });
}
