## Agent skills

### Issue tracker

Issues are tracked in this repo's GitHub Issues, via the `gh` CLI. See `docs/agents/issue-tracker.md`.

### Triage labels

Default vocabulary: `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: one `GLOSSARY.md` and `docs/adr/` at the repo root. See `docs/agents/domain.md`.

### Bar entry and panel

The bar glyph is the mouse (`GLYPH_MOUSE` in `Model.js`), an owner decision. For clicks, label and settings, read `/usr/share/omarchy/shell/plugins/bar/README.md` ("Icon geometry") and the shell's battery widget, `/usr/share/omarchy/shell/plugins/panels/power/Panel.qml`. The ATTACK SHARK X3 plugin (`~/.config/omarchy/plugins/com.aeonarc.attack-shark-x3/`) copies this panel; a layout change here is a candidate for it too.

### Live test

Before trying a change on the running bar or the real mouse, read `docs/agents/live-test.md`.
