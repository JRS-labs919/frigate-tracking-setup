# Frigate tracking setup (JRS labs)

Everything needed to run the JRS labs build of [Frigate](https://frigate.video)
with the same camera setup: pan-tilt cameras that follow a person, and a clip of
each visit that stays on the person.

The Frigate code itself is in
[JRS-labs919/frigate](https://github.com/JRS-labs919/frigate) (branch
`jrs-0.18`, based on Frigate 0.18.2). This repository is the installer, the
config and the helper tools around it.

## What you get

- **Tracking.** When a person shows up, the camera pans and tilts to keep them
  in view. If it loses them it carries on in the direction they were walking
  and looks for them, then goes back to its resting view.
- **Tracking clips.** Each visit becomes one video: 5 seconds of the full view
  before, a close-up that follows the person, and 5 seconds of the full view
  after they are gone. On a dual lens camera the close-up comes from the zoom
  lens while the person is far away and from the wide lens once they are near.
  Clips are on the **Clips** page and are deleted after 2 days.
- **Faces.** Frigate's face recognition, with a face read on the zoom lens also
  naming the person on the wide lens.
- A restyled web interface, and you stay signed in for 90 days.

## What you need

- A PC that stays on, running Linux, with [Docker](https://docs.docker.com/engine/install/)
  and the Docker Compose plugin. Windows works through WSL 2 with Docker
  Desktop, but that has not been tried with this kit.
- About 15 GB of free disk for the build, plus space for clips.
- A processor with 6 or more cores for two 4K cameras. An NVIDIA card helps a
  lot (the setup this came from uses a laptop with a 4 GB Quadro T2000).
- Cameras, wired to the same network as the PC:
  - **Reolink TrackMix PoE** (dual lens) and/or
  - **Reolink E1 Outdoor SE PoE** (single lens).

  The config has the measured motor speeds for these two. Other pan-tilt
  cameras that speak ONVIF can work, but you have to measure them first (see
  [Other cameras](#other-cameras)).

On each camera, in the Reolink app under *Settings > Network > Advanced > Server
settings* (the wording differs a little between models), turn on **RTSP**,
**ONVIF** and **HTTPS**. Give each camera a fixed address in your router so it
does not change.

## Install

### Step 1: get this folder

```bash
git clone https://github.com/JRS-labs919/frigate-tracking-setup.git
cd frigate-tracking-setup
```

### Step 2: build

```bash
./install.sh            # PC without an NVIDIA card
./install.sh nvidia     # PC with an NVIDIA card
```

This downloads the Frigate source, builds it, and creates `config/config.yml`
and `.env` for you. It takes 10 to 30 minutes the first time. For the NVIDIA
build the PC also needs the NVIDIA driver and the
[NVIDIA container toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html).

### Step 3: fill in your cameras

1. **Camera login.** Open `.env` and put in the user name and password you use
   to log in to the cameras.
2. **Camera addresses.** Open `config/config.yml` and replace every
   `CAMERA_1_ADDRESS` (the TrackMix) and `CAMERA_2_ADDRESS` (the E1) with that
   camera's address, for example `192.168.1.50`.
3. **Only one of the two cameras?** Delete the other one from
   `config/config.yml`: its lines under `go2rtc: streams:` and its blocks under
   `cameras:`. The comments in the file mark them.
4. **NVIDIA card?** In `config/config.yml`, remove the `#` from the two lines
   `ffmpeg:` and `hwaccel_args: preset-nvidia`.
5. **Detection model.** Run:

   ```bash
   ./tools/get_model.sh
   ```

   It builds the YOLOv9 model Frigate uses to find people and saves it as
   `config/model_cache/yolov9-s-320.onnx` (5 to 15 minutes).

### Step 4: start

```bash
docker compose up -d                                           # no NVIDIA card
docker compose -f compose.yaml -f compose.nvidia.yaml up -d    # NVIDIA card
```

Frigate makes an `admin` account on the first start. Get its password with:

```bash
docker compose logs frigate | grep -i -A3 "password"
```

Then open `http://<address of the PC>:8971` in a browser and log in. Change the
password under *Settings > Users*.

If the page does not come up, look at `docker compose logs frigate`. A typing
mistake in `config.yml` is reported there with its line.

### Step 5: save the resting view

The camera returns to a preset named `frigate_home` when nobody is in view.
Point each camera where it should rest (with the arrows in Frigate's live view
or the Reolink app), then:

```bash
./tools/ptz.sh save-home cam_1
./tools/ptz.sh save-home cam_2
docker compose restart
```

Your other presets on the camera are left alone.

### Step 6: check tracking

Open a camera in the live view. The tracking switch (a person in a target) in
the top bar should be on. Walk through the view: the camera should follow, and
a minute or two after you leave, the clip appears on the **Clips** page.
Cutting a clip takes roughly 2 to 4 times its length, one clip at a time.

## Settings worth knowing

All in `config/config.yml`, under each camera's `onvif: autotracking:`.

| Setting | What it does |
| --- | --- |
| `required_zones: []` | Empty means a person anywhere in view is tracked. To track only in part of the view, draw zones in *Settings > Zones* and list their names here. A zone must reach the bottom edge of the picture where people walk out of it. |
| `timeout` | Seconds without the person before the camera goes home. |
| `continuous: search_reach` | How far the camera goes on looking after it loses the person (1.0 is half a picture width). `0` turns the search off. |
| `clips: retain_days` | Days a clip is kept. |
| `clips: follow: pre_roll` / `post_roll` | Seconds of full view before and after. |
| `clips: follow: far_max_upscale` | How far the zoom lens's picture is enlarged for a distant person (up to 6). Higher is closer but softer. |
| `clips: follow: keep_recordings` | `true` also keeps the unedited recordings next to each clip. |
| `clips: follow: cooldown` | Pause in seconds between cutting two clips. |

Frigate's own continuous recording is off in this config (`record: enabled:
false`); turn it on if you want it and have the disk.

## Other cameras

A camera this build can track with needs ONVIF pan and tilt ("continuous move").
Frigate has to know how fast its motor is, and that differs per model:

1. Add the camera to `config/config.yml` by copying the `cam_2` block and its
   `go2rtc` streams (change the stream paths to your camera's), with
   `autotracking: enabled: false` for now. Restart.
2. In daylight, with the camera looking at something with detail, run:

   ```bash
   ./tools/ptz.sh calibrate my_camera
   ```

   The camera makes short moves and comes back, and the tool prints the
   `emulated_relative_move` lines to put in the config. If a move leaves the
   picture, try `--short 0.2 --long 0.5`.
3. Put the numbers in, set `autotracking: enabled: true`, restart.

Cameras with several real motor speeds (the TrackMix has three) can list them
under `continuous: speeds` so the camera can glide with a walking person.
Cameras with one fast speed (the E1) should use the `cam_2` settings: short
moves, and the clip does the smooth framing.

`./tools/ptz.sh presets my_camera` lists the presets saved on a camera.

## Updating

```bash
git pull
./install.sh            # or: ./install.sh nvidia
docker compose up -d    # add the nvidia file as in step 4 if you use it
```

Your `config/config.yml`, `.env`, clips and faces are kept.

## If something is wrong

- **No picture from a camera:** check the address, the login in `.env`, and
  that RTSP is on in the camera. `docker compose logs frigate | grep -i rtsp`.
- **Camera does not move:** ONVIF must be on in the camera (port 8000).
  `./tools/ptz.sh presets cam_1` should list presets; if it gives an error, the
  login or ONVIF is the problem.
- **Camera moves but never goes home:** the `frigate_home` preset is missing;
  do step 5.
- **Tracking is jerky or late, the PC is loud:** 4K detection is heavy. Without
  an NVIDIA card, set `detect` to `width: 1920`, `height: 1080` on the 4K
  cameras.
- **Clips never appear:** look for "tracking" lines in `docker compose logs
  frigate`. The detection model must be a `yolo-generic` one, as installed by
  `get_model.sh`.
- **Restarting drops clips that are still waiting to be cut.** On a busy day
  wait until the Clips page has caught up before `docker compose restart`.

## What has and has not been tried

Tried: the build in `install.sh` (without NVIDIA), the model script, a start of
the built image with the example config (no cameras attached), and the tracking and clips
themselves, which run daily on the two camera models above with an NVIDIA
card. Not tried: `./install.sh nvidia` exactly as written here (the working
setup builds the same pieces in a different order), `ptz.sh calibrate` on a
real camera (its measuring is tested on test pictures only), Windows.

## Licence and credits

This kit is MIT licensed. Frigate is by Blake Blackshear and the Frigate
contributors (MIT). The YOLOv9 model that `get_model.sh` builds is by
WongKinYiu and is GPL-3.0.
