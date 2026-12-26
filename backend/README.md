# NERO backend 0.2

Python 3.12 backend for Desktop and Discord: provider registry, scoped history/memory, bounded context, opt-in heuristic Router, usage/billing and voice orchestration. GPU is not required for CPU STT. Installed releases use isolated frozen backend/STT runtimes; never copy a working profile or credentials into release resources.

For development, create a Python 3.12 virtual environment and install requirements.lock from this directory. Run tests with pytest; generate the deterministic activation sound from the repository root with `node scripts/ensure-activation-sound.mjs` first. Do not call paid providers to run offline tests. See [provider contracts](../docs/AI_PROVIDERS.md), [packaging](../packaging/README.md) and [current release notes](../docs/RELEASE_0_2_0_ALPHA_1.md).
