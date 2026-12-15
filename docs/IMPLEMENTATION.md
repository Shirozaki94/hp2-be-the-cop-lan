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

## Be the Cop prototype

On PC 242 the grid constructors take the model and skin from fields `+0x3C` and `+0x40` in the native human roster. The appearance lookup at VA `0x430610` selects the dedicated entry for skin `0x10`. When explicitly enabled, the prototype writes only slot 0's skin in the finalized two-driver LAN roster, ahead of the car constructors. Both peers do the same against their native roster. The constructor at VA `0x41C1D0` saves the requested skin to actor `+0x1F34`, which the completion probe reads back.

The native grid branches on roster field `+0x08` before selecting a remote driver. With that field set, VA `0x4CA0E0` constructs a local police controller for a local player index and an AI unit for index `-1`. The prototype keeps this field clear so slot 0 uses the native human network path on both PCs. A later change needs to connect the local police controls to that LAN path, including how arrests reach the other driver and how they count toward the result.
