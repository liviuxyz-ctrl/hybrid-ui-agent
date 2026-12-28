# X11 vs Wayland: which is safer for a co-existing local agent?

## Verdict

**Wayland + AT-SPI semantic actions is the safer default** when the agent must run alongside a user who keeps using their own mouse and keyboard.

**X11 is easier to fully automate but unsafe to share.** It should be used only on an isolated display (Xvfb), dedicated VM/user session, or trusted single-purpose desktop. This repository now follows that rule for automated runs.

## Why

| Concern | X11 | Wayland |
|---|---|---|
| **Session trust model** | Any connected X11 client can often observe input, capture the screen, and inject events across applications. | Clients are isolated. Screen capture and global input require compositor protocols or a user-approved desktop portal. |
| **Pointer and keyboard ownership** | `xdotool`/XTEST injects into the shared seat: the real pointer moves, the focused window can change, and agent keystrokes are indistinguishable from the user's. | AT-SPI semantic `invoke`/`set_text`/`focus` calls target a specific accessible node over D-Bus; they do not move the pointer or inject global keyboard events. |
| **Risk of silent cross-talk** | High. In this very project, a visible WSLg X11 test window received characters while the user typed in the chat. That is the shared-input problem, not a bug in the harness. | The isolated Sway session used here has its own `XDG_RUNTIME_DIR` and `WAYLAND_DISPLAY`; the user's WSLg session is a different compositor and cannot receive its events. |
| **Screenshots** | Easy to capture any window; useful for automation, but also means any X11 client can read the screen. WSLg XWayland root capture fails (`BadMatch`), so we use per-window `xwd -id`. | More private: grim/wlr-screencopy works on wlroots/Sway; WSLg's Weston lacks that protocol; full GNOME/KDE requires portal consent. |
| **Hitbox coordinates** | Desktop screen coordinates; global pointer click works when the target is visible and on top. | Window-local coordinates. Without a compositor origin/portal they must not be passed to global input; ours fails closed. |
| **What we verified here** | Real Mousepad 0.6.1: AT-SPI edit + Save, real hitbox click on File, xdotool typing, exact disk/buffer match — **on private Xvfb**. Earlier WSLg X11 evidence was captured before switching to isolated tests. | Real Mousepad 0.6.1: AT-SPI clear/focus/menu/Save and wtype typing — **on private headless Sway**. WSLg Weston supports the semantic path but not grim/wtype. |

## What “never bother the user” means in practice

1. **Default automation never attaches to the user's `DISPLAY=:0` or WSLg Wayland.** X11 runs use private Xvfb; Wayland runs use private headless Sway.
2. **No global pointer or keyboard on the user's seat.** The user can keep typing while an isolated run executes; the run cannot see those keystrokes or move that pointer.
3. **Semantic first.** For any real same-session assistant, prefer AT-SPI `invoke`/`set_text` and only request pixel/keyboard through an explicit policy flag.
4. **Fail closed.** `WaylandBackend.click` and `WaylandBackend.key` raise `BackendUnavailable` rather than falling back to X11 coordinates. Wayland coordinates are labelled window-relative/unverified.
5. **User consent for real Wayland global input.** A production GNOME/KDE story must use xdg-desktop-portal ScreenCast + RemoteDesktop/libei with explicit grants, or a dedicated VM/session. WSLg Weston lacks the virtual-keyboard protocol; Sway headless supports wtype but not a verified pointer path in these probes.

## Why not Docker?

WSL already supplies real protocols without an extra container layer: Xvfb is a real X server, Sway is a real wlroots Wayland compositor, AT-SPI is real D-Bus accessibility. Docker would add packaging/reproducibility — useful for CI and a future distribution — but it does not fix shared-display security and is not required to prove the control path. A full Ubuntu GNOME Wayland/Xorg **VM** remains the right next acceptance environment for portals, HiDPI and real user co-use.

## Recommended product modes

| Mode | Display | Input policy | Use |
|---|---|---|---|
| **Observe** | Any isolated display | none | Safe read-only inspection |
| **Semantic control** | User's Wayland session (AT-SPI) or isolated Sway | AT-SPI `invoke`/`set_text`/`focus` only | Best default for co-use; does not use global pointer/keyboard |
| **X11 isolated automation** | Xvfb / VM | semantic + trusted-hitbox xdotool + key/text | Reproducible tests, legacy apps, unattended jobs |
| **Wayland virtual-input** | Dedicated Sway/VM, or portal-approved GNOME/KDE | wtype / portal RemoteDesktop, explicitly enabled | Future; needs per-compositor validation and consent UX |

## Hard limits

- Semantic actions still change the target app's state. If an app is shared with the user, an `invoke` can still delete data or send something. Use app allowlists, confirmations for destructive actions, and per-app scopes.
- AT-SPI is not a security sandbox: any process on the same D-Bus session can expose or call accessible actions. Run untrusted apps/agents in a dedicated VM/session.
- Our isolation protects the **user's input and display**, not against a malicious agent with the same Unix user privileges.
- No test yet proves background editing while the same app is actively used by a person. That is the next Wayland semantic co-use experiment.
