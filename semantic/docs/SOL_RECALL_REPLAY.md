# Inspect a frozen private Sol report

From the repository root, set `RESULT` to the private directory containing `freeze.json`. Run the following command with the project's Python environment.

```sh
PYTHONPATH=semantic/src python3 tools/replay_recall.py "$RESULT"
```

The command compares the saved predictions, audit, claim list, archived responses and any recorded question file against the hashes in the manifest. It prints only an aggregate count. It does not reconstruct a deck, call a model, access Supabase, train a model or write any files. A passing check establishes consistency with the local manifest. It cannot establish that an inference was correct or that a previous run is eligible for publication.

Historical reports and their answers remain available for inspection. The former four-argument replay command and its editor workflow have been retired. Keep private evidence, answers and model responses outside the checkout.

## Current runs

The worker verifies the current source permissions and reader version. Direct readers attach each finding to its cited observations. A separate optional synthesis can connect evidence from multiple source families. An unresolved image stays in the inventory and contributes no evidence to synthesis. Missing coverage remains unknown.

The worker accepts a final result only when the owner-bound proof, verification marker and every claim’s decision match the current reader. A prewarm, an empty decision map or a historical editor result cannot complete the import. The worker builds cards from the verified findings under the current database selection policy.
