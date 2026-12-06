#!/bin/bash
# Owner's hook proof: a merge into main touching an unapproved requirement is refused by the quick hook, then passes once approved.
set -u
REPO=$(git rev-parse --show-toplevel)
T=$(mktemp -d)
mkdir -p "$T/bin"
cat > "$T/bin/iaso" <<EOF
#!/bin/bash
PYTHONPATH="$REPO/src" exec python3 -m iaso "\$@"
EOF
chmod +x "$T/bin/iaso"
export PATH="$T/bin:$PATH"
S="$T/scratch"
git init -q -b main "$S"
git -C "$S" config user.email o@example.com
git -C "$S" config user.name owner
iaso init --root "$S" >/dev/null
git -C "$S" add -A; git -C "$S" commit -qm base
git -C "$S" checkout -qb feat
iaso new requirement --root "$S" --title "Greeting works" --statement "The program prints hello." >/dev/null
echo 'print("hello")' > "$S/hello.py"
git -C "$S" add -A; git -C "$S" commit -qm "add greeting"
git -C "$S" checkout -q main
echo "=== 1. git merge of a branch with an unapproved requirement (expect: refused, plain words) ==="
git -C "$S" merge --no-ff feat -m merge; echo "exit $?"
echo
echo "=== 2. Now approve it: in a real session the agent shows it working, asks 'Did you see it working?' in the question tool, you answer yes ==="
echo "Then run in $S:  git commit --no-edit   (expect: the merge is recorded)"
echo "=== 3. Then with a remote: git push runs the check with the covering tests only (no full suite unless pending) ==="
echo "scratch repo kept at $S"
