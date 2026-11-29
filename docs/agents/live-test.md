# Live test

How to try a change on the running bar and the real mouse.

## Loading the code

- The shell loads the plugin from the main checkout, `~/.config/omarchy/plugins/com.aeonarc.delux-m900`, never from `.worktrees/`. To try a branch, check it out there (detached is fine).
- After the checkout, run `omarchy restart shell`. Hot reload keeps the old QML after a git checkout.
- Open and close the panel without clicking: `omarchy-shell com.aeonarc.delux-m900 open` and `close`; `status` prints the connection and battery level.

## The mouse

- A sleeping mouse ACKs nothing: `m900-hid apply` ends with `{"ok": false, "error": "timeout"}`. Ask the owner to move the mouse right before each apply.
- Only the owner can press the mouse buttons. Ask, then read the result from the receiver or the saved profile, `~/.local/state/delux-m900/profile.json`.
- The receiver is `1d57:fa60`, the same id as the ATTACK SHARK X3 receiver. With both plugged in there are two candidate `hidraw` nodes, and `m900-hid` writes only to the one where a model `0x3d` report arrives (`docs/re/findings.md`, "Identifying the paired mouse").
- Reading the receiver is safe while the plugin runs: every reader gets every input report.

## An apply without the panel

From the repo root, resend the saved polling rate. The mouse ACKs it and the saved profile stays the same:

```sh
P=~/.local/state/delux-m900/profile.json
python3 m900-hid apply "$(jq -c . "$P")" 060901748b00000000
```

`060901748b00000000` is report 0x06 for `polling` 3 and `pollingHs` 6, the factory values; for another profile, build the hex with `report6` in `Model.js`. Expect `{"ok": true}`. `other-mouse` means the only receiver plugged in carries another mouse, and nothing was written.

## Tools

- `python3 -I tools/listen.py /dev/hidrawN <seconds>`: prints the receiver's input reports and sends nothing.
- `python3 -I tools/powerlog.py /dev/hidrawN <seconds>`: logs each battery change with a timestamp.
- `python3 -I tools/sendfeat.py /dev/hidrawN "<hex>" [seconds]`: sends one feature report and prints the ACK. It writes to whichever mouse is on that node; check the model byte with `listen.py` first.
- `sudo python3 -I tools/rate.py /dev/input/eventN`: measures the polling rate while the mouse moves.
