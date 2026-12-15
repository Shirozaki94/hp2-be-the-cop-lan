# Implementation and open questions

## What the mod does

- A two-pilot LAN race has three AI racers, three civilian cars, four police patrols and four reserves. Each pilot owns two patrols and two reserves.
- Both pilots can receive the other pilot's patrols, roadblock cars, spike strips and helicopter. Radio announcements originate on either PC and are replayed through the host.
- r38 starts idle local patrols in separate sectors using track-native spawn records. It prefers opposite headings when suitable points exist. The game handles the transition from patrol to pursuit. r39 adds diagnostics for police motion during a pursuit.

## How it works

The Python launcher opens the 32-bit Windows game under the debugger and registers probes for the supported PC 242 executable. At grid construction it reads the confirmed human car selections and fills the remaining slots with native vehicles. Bot selections are deterministic across peers and are based on the host's car class. The vehicle budget stays at 16 after a crash was observed while allocating index 16.

The mod sends authenticated, race-scoped UDP messages on port 47852. The host supplies bot and traffic poses. Each pilot publishes the police units in its own group. Clients interpolate poses on playback and match each received car to a native game slot before updating its transform. The mod uses native placement and activation for police replicas and uses available native objects for spike strips and helicopters. This keeps collision participation possible. Collision equivalence still needs a test.

The host distributes radio events in order. A client submits its own native radio samples, and the host schedules their replay. Event retransmission avoids replaying duplicate packets. Position snapshots use a separate stream.

## What we still need to identify

- **Patrols that appear to spin their wheels in place.** r38 logs confirmed two native patrol starts on each PC and replica activation in both directions. They did not record movement per slot through the transition to pursuit. Compare r39 motion samples for the same owner and replica. A stationary owner points to native AI or a physical obstruction. A moving owner and stationary replica point to replication or rendering.
- **Two-car roadblocks and helicopters.** Some earlier tests showed only one replicated roadblock car. Record whether both native reserve units were created, transmitted and activated. Check the helicopter pool and verify visual results from both seats.
- **Host switching.** A previous session produced Windows socket error 10049 after the client became host while the INI still pointed to the previous host. Test promotion with the correct Radmin address and investigate automatic host discovery.
- **Race finish and distance.** Retest AI and traffic far apart, including when one player finishes first. Earlier logs showed positions arriving while players still reported flicker.
- **Observer.** Keep Observer separate from the two-driver baseline. Verify the radio there and document which physical replicas are visible.

## Be the Cop

On PC 242 the human constructors take the model and skin from fields `+0x3C` and `+0x40` in the native roster. The appearance lookup at VA `0x430610` selects the dedicated entry for skin `0x10`. On each PC the mod sets the slot 0 skin before construction and confirms the roster field and actor slot when the grid is ready. Actor `+0x1F34` holds the controller pointer.

Both cars use the human network controllers. The siren uses actor `+0x62B`, which is read by the native audio paths at VA `0x51AB08` and `0x51B2AC`. On the guest, the mod selects the native remote siren path for the host's audio candidate while the siren is on. The host's siren state and confirmed arrest travel through the acknowledged race event stream. The mode adds a marker to the LAN race signature so compatible peers must enable the mode together.

The host validates F8 against both drivers' native physics and race records for 180 consecutive simulation steps. On each PC, VA `0x503EE0` records the guest's arrest in the LAN race and owns the race result. A short-lived condition in the native `Hud_BustedOverlay` callback at VA `0x477711` displays the notice on both PCs. The HUD callback leaves the single-player arrest scene's state untouched.
