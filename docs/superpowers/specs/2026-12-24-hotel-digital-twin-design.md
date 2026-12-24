# Hotel Digital Twin — Design

Date: 2026-12-24
Status: awaiting owner approval. Saved at the owner's request; not yet approved
to build. No cloud instance has been started and nothing has been downloaded.

Builds on: `2026-12-22-hotel-room-turnover-design.md` (the live room board).

## 1. Intent and why

A 3D model of the reference hotel that follows the live system: room colours,
door locks, cameras and people move as events arrive. The owner asked for a
digital twin to help visualise the hotel, with a building, cameras, door lock
sensors, simulated humans and a front desk, using NVIDIA Omniverse assets from
Hugging Face.

## 2. What the owner has decided

- Build the environment in NVIDIA Isaac Sim, version 6 or higher.
- Run it on an NVIDIA Brev cloud instance, paid with the owner's Brev credits.
- Have an agent harness build it, following NVIDIA's documentation (section 4).
- Stream it with `kit-app-template`, once the simulations are ready.
- Use NVIDIA's 3D assets on Hugging Face.
- Carried over from the first design: identities stay hidden; no cameras inside
  rooms; no new sensors beyond door locks and shared-area cameras.

The owner first suggested a Jupyter notebook, then the harness. Section 5
treats the harness as the main tool and keeps one notebook.

## 3. Goals, non-goals, anti-goals

**Goals**

1. The whole hotel in one scene: 5 floors x 4 rooms, lift, lobby with front
   desk, entrance and parking.
2. Room colours always match the board: blue, yellow, green, grey.
3. Every camera and door lock is visible and shows its state.
4. Guests, cleaners and front desk staff are visible and move with events.
5. The scene can be rebuilt from files in this repository.

**Non-goals:** real camera feeds, face masking of real video, training a
detection model, robots, photorealistic guest rooms.

**Anti-goals:** a scene that looks alive but does not match the system's state;
any real person's likeness; a control port reachable from the internet; an
instance left running and billing.

## 4. The harness

The harness is a coding agent (Claude Code, Codex or Cursor) using the **Agent
Skills** that ship with Isaac Sim. The owner heard of this at an NVIDIA session
whose speaker built a lathe simulation this way. No public page about that demo
was found; if the session used another document, it should be read first.

- Isaac Sim runs with the extension `isaacsim.code_editor.python_server`
  enabled, listening on `127.0.0.1:8226`.
- The agent sends Python to it, takes screenshots, checks and corrects.
- Method from the `isaac-sim-orchestrator` skill: prove each capability alone,
  then combine them one at a time, then validate, then record what was learned.

Skills expected to matter: `isaac-sim-installation`, `isaac-sim-workflow`,
`isaac-sim-orchestrator`, `isaac-sim-remote`, `usd-pipeline`,
`usd-composition-architecture`, `spatial-reasoning`, `isaac-camera`,
`place-camera-max-coverage`, `action-and-event-data-generation`,
`isaac-sim-rendering`, `isaac-sim-validator`, `isaac-sim-troubleshooting`.

## 5. Approaches considered

| Approach | Trade-off |
|---|---|
| 3D tab in the web dashboard (Three.js) | Runs on any laptop, but assets need converting from USD and the owner chose Isaac Sim |
| Isaac Sim driven from Jupyter notebooks | Repeatable, but slower to iterate; blocking cells freeze the simulator |
| **Isaac Sim driven by the agent harness** (chosen) | Fast checking against screenshots; needs a cloud GPU |

Generated scene code is kept as plain Python modules, plus one notebook that
rebuilds the hotel from them.

## 6. Machine

- One Brev instance with one L40S GPU, the type in NVIDIA's Brev guide for Isaac
  Sim. GPUs without ray-tracing cores (A100, H100) are not supported.
- Isaac Sim 6.3. NVIDIA's minimum: RTX 4080 class, 16 GB video memory, 32 GB
  RAM, 50 GB disk; Ubuntu 24.04 or 26.04, or Windows 11. NVIDIA driver on Linux
  595.58.03.
- Install method: the standalone binary, the default in NVIDIA's installation
  skill. It includes the skills and the people-simulation launcher.
- The hotel server and its simulator run on the same instance.
- The agent reaches the instance over SSH only.
- Price: "from $1.18/hr" was seen in a search result and is **not confirmed**.
  The real rate must be shown to the owner and approved before starting.

The owner's laptop has AMD integrated graphics and cannot run Isaac Sim.

## 7. The scene

**Building.** Generated in code from `backend/app/hotel.py`, so the model and
the system share one layout. Rooms are `101`-`504`; numbers 1 and 2 are
standard, 3 deluxe, 4 suite. Walls are cut away so the inside is visible.

**Furniture.** From `nvidia/simready-assets` on Hugging Face (CC-BY-4.0: credit
is required). Folders seen there that fit:

| Use | Asset folder |
|---|---|
| Front desk | `fixture_counter_a01`, `desk_a01` |
| Lobby | `sofa_visitor_a01`, `furniture_counter_coffeeStation_a01`, `textileDecor_doormat_a01` |
| Luggage | `cart_luggage_platform_a01`, `personal_duffelBag_a01`, `personal_toteBag_a01` |
| Rooms | `bedding_a01`, `env_door_woodenOld_b01` |
| Ceiling | `lamp_ceiling_50cm_square_a01` |
| Cleaning | `cleaning_wetFloorSign_folding_a01` |

The library has no hotel building, hotel bed, CCTV camera, door lock, suitcase
or people. Those are built from simple shapes, except people (below). Assets
are large (`bedding_a01` has over 150 MB of textures), so check the total size
first and ask the owner before downloading more than about 1 GB.

**Cameras.** The nine the system already knows: `cam-floor-1` to `cam-floor-5`,
`cam-lift`, `cam-lobby`, `cam-entrance`, `cam-parking`. Each has a body and a
visible view cone, and the cone turns grey when the camera is offline.

**Door locks.** One per room door, showing door open, door closed or lock
offline. The system has no separate "locked" state, so the twin must not invent
one.

**People.** Isaac Sim's own synthetic characters, never a real likeness: guest
parties, cleaners and front desk staff. Guest movement is manager-only
information in this system, so any view that shows guests is for managers.

## 8. Live data

The twin follows events the system already records:

| Event | In the scene |
|---|---|
| `booking.checked_in` | A party appears at the front desk |
| `camera.entered_room`, `camera.left_room` | The party goes into or leaves its room |
| `camera.zone_seen` | The party walks to that corridor, the lift, lobby, entrance or parking |
| `camera.left_building`, `camera.returned_building`, `camera.vehicle_left` | The party leaves, returns or drives away |
| `lock.door_opened`, `lock.door_closed` | The door moves |
| `lock.offline`, `lock.online`, `camera.offline`, `camera.online` | The device changes state |
| `cleaning.started`, `cleaning.finished` | A cleaner enters or leaves the room |

Room colour comes from the board, never worked out again in the twin.

**Gap to close:** the dashboard feed (`/ws`) sends room views only, without the
last zone, door movements or individual camera states. The twin needs a small
manager-only feed for these. The feed's shape is left to the build plan.

## 9. Streaming (last step)

A `kit-app-template` application with its streaming layer
(`omni.kit.livestream.app`), shown in a Chromium browser through NVIDIA's
`web-viewer-sample`. Open points for the build plan:

- The viewer and this project's dashboard both default to port 5173.
- Isaac Sim's own stream uses TCP 49100 and UDP 47998 and has no password or
  encryption. Any exposed port is limited to the owner's IP address.
- Brev's tunnels carry web traffic only, so the video needs directly exposed
  ports. Not confirmed for every Brev provider.
- Whether the live-data code and characters work unchanged in a
  `kit-app-template` application is not confirmed.

## 10. Build order

Each step is checked with a screenshot before the next.

1. Instance, Isaac Sim and the harness connection.
2. One room and its corridor, furnished.
3. One camera with its cone, and one door lock.
4. One guest walking from room to lift when an event arrives.
5. The live feed: one room follows the running simulator.
6. All five floors, the lobby, front desk, entrance and parking.
7. All parties, cleaners and staff through a full simulated day.
8. Streaming through `kit-app-template`.

**Done means:** during a full simulated day every room's colour in the scene
matches the board, every camera and lock outage shows, and each party's place
matches its last event.

## 11. Risks

- **Walking a guest on demand is unproven.** NVIDIA's people tools use planned
  routines (`wander`, `patrol`, `stop`). No documented way was found to send one
  character somewhere when an event arrives. Hence step 4 comes early. Fallback:
  move characters along paths in our own code, which looks less natural.
- **The control port runs any Python.** Keep it on `127.0.0.1`, reached only
  over SSH.
- **Cost.** The instance bills while running. Stop it at every pause.
- **Performance** with 20 furnished rooms and many characters is unknown;
  reuse one copy of each asset and shrink textures if needed.

## 12. What only the owner can do

1. Approve this design.
2. Sign in to Brev in the browser. Its tool is documented for Windows through
   WSL only; Ubuntu 24.04 is already installed there. It is not installed yet.
3. Accept NVIDIA's Isaac Sim licence.
4. Approve the hourly rate before the instance starts.

## 13. Next step

After approval, write the build plan (`superpowers:writing-plans`), then work on
`feature/digital-twin` from `develop`, as described in `CONTRIBUTING.md`.

## Sources

- Agent Skills: https://docs.isaacsim.omniverse.nvidia.com/latest/development_tools/agent_skills.html
- Skills index: https://github.com/isaac-sim/IsaacSim/blob/main/skills/SKILLS.md
- Isaac Sim requirements: https://docs.isaacsim.omniverse.nvidia.com/latest/installation/requirements.html
- Isaac Sim on Brev: https://docs.isaacsim.omniverse.nvidia.com/latest/installation/install_advanced_cloud_setup_brev.html
- Brev command-line tool: https://docs.nvidia.com/brev/cli/getting-started.md
- Kit application streaming: https://docs.omniverse.nvidia.com/kit/docs/kit-app-template/latest/docs/streaming.html
- NVIDIA SimReady assets: https://huggingface.co/datasets/nvidia/simready-assets
