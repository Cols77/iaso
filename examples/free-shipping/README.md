# Free-shipping example

A tiny Python project to try IASO on without risking a real one. It has one rule: orders over
EUR 100 ship free (EUR 100.00 exactly pays the EUR 4.90 fee), and a pytest suite that checks it.

## Try it

1. Copy this folder out of the IASO repository, so nothing of yours is touched:

   ```
   cp -r examples/free-shipping ~/free-shipping-try
   cd ~/free-shipping-try
   git init && git add . && git commit -m "start"
   python -m pytest -q
   ```

2. Open Claude Code in that folder, with the IASO plugin installed
   ([getting started](../../docs/getting-started.md)), and type `/iaso init`.
3. Record the rule: `/iaso intent orders over EUR 100 ship free; exactly EUR 100 pays shipping`.
   Answer the questions it asks.
4. Ask the agent for a change, for example "orders over EUR 150 should ship free". The rule you
   recorded now disagrees with the code, so IASO asks you one question instead of letting the
   change slip by.
5. Look around: `/iaso status`, `/iaso explain shipping`.

Delete the copy when you are done.
