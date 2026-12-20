#!/bin/bash
# Keep only the skills listed below; rename some. Fails loudly if upstream moves a kept skill,
# or if a kept skill calls the Skill tool for one no plugin in this marketplace ships.
set -euo pipefail
repo=$(cd "$(dirname "$0")/.." && pwd)
keep=(engineering/ask-matt engineering/tdd engineering/diagnosing-bugs engineering/codebase-design
      engineering/wayfinder engineering/retro engineering/improve-codebase-architecture engineering/triage
      engineering/research engineering/wizard productivity/grilling productivity/grill-me
      productivity/wait-what productivity/teach productivity/to-questionnaire
      engineering/domain-modeling engineering/prototype productivity/writing-for-agents)
renames=(ask-matt:compass diagnosing-bugs:diag to-questionnaire:questionnaire)

for s in "${keep[@]}"; do
  [ -f "skills/$s/SKILL.md" ] || { echo "patch: skills/$s not found upstream" >&2; exit 1; }
done
while IFS= read -r d; do
  printf '%s\n' "${keep[@]}" | grep -qx "${d#skills/}" || rm -rf "$d"
done < <(find skills -name SKILL.md -exec dirname {} \;)
find skills -type d -empty -delete

for r in "${renames[@]}"; do
  old=${r%%:*} new=${r##*:}
  src=$(dirname "$(find skills -path "*/$old/SKILL.md")")
  mv "$src" "$(dirname "$src")/$new"
  # Lookarounds, not captured neighbours: a consumed trailing `/` hid the next `ask-matt/ask-matt`.
  find skills -name '*.md' -exec perl -pi -e "s{(?<![a-z-])\Q$old\E(?![a-z-])}{$new}g" {} +
done

# Skills invoked by name ("call the Skill tool with/for "x"") must ship here or in a sibling plugin.
python3 - "$repo" <<'PY'
import pathlib, re, sys
repo = pathlib.Path(sys.argv[1])
shipped = {p.parent.name for p in pathlib.Path("skills").glob("*/*/SKILL.md")}
shipped |= {p.parent.name for p in repo.glob("plugins/*/skills/*/SKILL.md")
            if p.parts[-4] != "mattpocock-skills"}
missing = set()
for md in pathlib.Path("skills").rglob("*.md"):
    for tail in re.findall(r"Skill tool\b([^.\n]*)", md.read_text()):
        for name in re.findall(r"[\"`]([a-z0-9-]+)[\"`]", tail):
            if name not in shipped:
                missing.add(f"{md}: {name}")
if missing:
    sys.exit("patch: kept skills invoke skills nothing ships:\n  " + "\n  ".join(sorted(missing)))
PY

python3 - <<'PY'
import json, pathlib
path = pathlib.Path(".claude-plugin/plugin.json")
d = json.loads(path.read_text())
d["skills"] = sorted(f"./{p.parent}" for p in pathlib.Path("skills").glob("*/*/SKILL.md"))
path.write_text(json.dumps(d, indent=2, ensure_ascii=False) + "\n")
PY
