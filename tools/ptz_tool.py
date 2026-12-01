"""Camera helper for the JRS labs Frigate build. Runs inside the Frigate container.

Use it through tools/ptz.sh:

    ./tools/ptz.sh presets   cam_1       list the presets saved on the camera
    ./tools/ptz.sh save-home cam_1       save the current view as "frigate_home"
    ./tools/ptz.sh calibrate cam_1       measure how fast the camera pans and tilts

It reads the camera's address from /config/config.yml and the login from the
FRIGATE_CAMERA_USER / FRIGATE_CAMERA_PASSWORD environment variables.
"""

import argparse
import asyncio
import os
import sys
import time
import urllib.request
from importlib.util import find_spec
from pathlib import Path

import cv2
import numpy as np
from onvif import ONVIFCamera
from ruamel.yaml import YAML

CONFIG = "/config/config.yml"
HOME_PRESET = "frigate_home"
# seconds to let the picture settle after the motor stops
SETTLE = 2.0


def fill_env(value: str) -> str:
    """Replace {FRIGATE_...} placeholders the way Frigate does."""
    for key, val in os.environ.items():
        if key.startswith("FRIGATE_"):
            value = value.replace("{" + key + "}", val)
    return value


def camera_settings(name: str) -> dict:
    with open(CONFIG) as f:
        config = YAML(typ="safe").load(f)

    cameras = config.get("cameras", {})

    if name not in cameras or "onvif" not in cameras[name]:
        with_onvif = [c for c, v in cameras.items() if "onvif" in v]
        sys.exit(f"No camera '{name}' with an onvif section. Choose from: {with_onvif}")

    onvif = cameras[name]["onvif"]
    return {
        "host": str(onvif["host"]),
        "port": int(onvif.get("port", 8000)),
        "user": fill_env(str(onvif.get("user", ""))),
        "password": fill_env(str(onvif.get("password", ""))),
        "autotracking": bool(onvif.get("autotracking", {}).get("enabled", False)),
    }


async def connect(settings: dict):
    """Return (camera, ptz service, profile token) for the camera."""
    camera = ONVIFCamera(
        settings["host"],
        settings["port"],
        settings["user"],
        settings["password"],
        wsdl_dir=str(Path(find_spec("onvif").origin).parent / "wsdl"),
    )
    await camera.update_xaddrs()
    media = await camera.create_media_service()
    profiles = await media.GetProfiles()
    profile = next((p for p in profiles if p.PTZConfiguration), None)

    if profile is None:
        sys.exit("This camera does not report pan/tilt support over ONVIF.")

    ptz = await camera.create_ptz_service()
    return camera, ptz, profile.token


async def presets(ptz, token) -> dict[str, str]:
    found = await ptz.GetPresets({"ProfileToken": token})
    return {(p.Name or f"preset {p.token}"): p.token for p in found}


async def cmd_presets(ptz, token, _args) -> None:
    found = await presets(ptz, token)

    if not found:
        print("No presets are saved on this camera.")

    for name, preset_token in found.items():
        print(f"  {preset_token}: {name}")


async def cmd_save_home(ptz, token, _args) -> None:
    found = await presets(ptz, token)
    request = {"ProfileToken": token, "PresetName": HOME_PRESET}

    if HOME_PRESET in found:
        # replace the existing one in place
        request["PresetToken"] = found[HOME_PRESET]

    result = await ptz.SetPreset(request)
    print(f"Saved the current view as '{HOME_PRESET}' (preset {result}).")
    print("Restart Frigate so it sees the preset: docker compose restart")


def grab(stream: str) -> np.ndarray:
    """A live frame from go2rtc (never a stale one)."""
    url = f"http://127.0.0.1:1984/api/frame.jpeg?src={stream}"

    with urllib.request.urlopen(url, timeout=15) as response:
        data = np.frombuffer(response.read(), np.uint8)

    frame = cv2.imdecode(data, cv2.IMREAD_GRAYSCALE)

    if frame is None:
        sys.exit(f"Could not read a frame from stream '{stream}'.")

    if frame.shape[1] > 1280:
        scale = 1280 / frame.shape[1]
        frame = cv2.resize(frame, None, fx=scale, fy=scale)

    return frame


def view_shift(before: np.ndarray, after: np.ndarray) -> tuple[float, float] | None:
    """How far the view moved between two frames.

    Returned as (pan, tilt) where 1.0 is from the middle of the picture to its
    edge. Positive pan means the view moved right, positive tilt means up.
    None when the two frames cannot be matched.
    """
    orb = cv2.ORB_create(3000)
    kp1, des1 = orb.detectAndCompute(before, None)
    kp2, des2 = orb.detectAndCompute(after, None)

    if des1 is None or des2 is None:
        return None

    matches = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=True).match(des1, des2)

    if len(matches) < 20:
        return None

    src = np.float32([kp1[m.queryIdx].pt for m in matches])
    dst = np.float32([kp2[m.trainIdx].pt for m in matches])
    matrix, inliers = cv2.estimateAffinePartial2D(src, dst, method=cv2.RANSAC)

    if matrix is None or inliers is None or int(inliers.sum()) < 12:
        return None

    # where the old middle of the picture went (not the translation term, which
    # is wrong as soon as the picture also rotates or scales a little)
    height, width = before.shape[:2]
    center = np.array([width / 2, height / 2, 1.0])
    moved = matrix @ center
    dx = moved[0] - center[0]
    dy = moved[1] - center[1]
    # scenery sliding left means the view went right; sliding down means up
    return (-dx / (width / 2), dy / (height / 2))


async def pulse(ptz, token, pan: float, tilt: float, seconds: float) -> None:
    request = ptz.create_type("ContinuousMove")
    request.ProfileToken = token
    request.Velocity = {"PanTilt": {"x": pan, "y": tilt}}
    await ptz.ContinuousMove(request)
    await asyncio.sleep(seconds)
    await ptz.Stop({"ProfileToken": token, "PanTilt": True, "Zoom": False})


async def measure(ptz, token, stream, axis, velocity, seconds) -> float | None:
    """Move for a time, measure, move back. Returns the shift on that axis."""
    pan, tilt = (velocity, 0.0) if axis == "pan" else (0.0, velocity)
    before = grab(stream)
    await pulse(ptz, token, pan, tilt, seconds)
    await asyncio.sleep(SETTLE)
    shift = view_shift(before, grab(stream))
    await pulse(ptz, token, -pan, -tilt, seconds)
    await asyncio.sleep(SETTLE)

    if shift is None:
        return None

    return abs(shift[0] if axis == "pan" else shift[1])


async def cmd_calibrate(ptz, token, args) -> None:
    if args.settings["autotracking"]:
        print(
            "Autotracking is enabled for this camera in the config. Switch it off\n"
            "for the camera in the Frigate web interface while this runs, or the\n"
            "two will fight over the motor.\n"
        )

    stream = args.stream or f"{args.camera}_live"
    short, long = args.short, args.long
    print(f"Measuring on stream '{stream}'. The camera will move and come back.")
    print("Point it at a scene with detail (not sky or a blank wall), in daylight.\n")
    results = []

    for velocity in args.velocity:
        for axis in ("pan", "tilt"):
            a = await measure(ptz, token, stream, axis, velocity, short)
            b = await measure(ptz, token, stream, axis, velocity, long)

            if a is None or b is None or b <= a:
                print(
                    f"  velocity {velocity} {axis}: could not measure "
                    "(too little detail in view, or the move left the picture; "
                    "try --short 0.2 --long 0.5)"
                )
                continue

            rate = (b - a) / (long - short)
            # the camera travels a little after the stop command
            latency = max(0.0, a / rate - short)
            results.append((velocity, axis, rate, latency))
            print(
                f"  velocity {velocity} {axis}: rate {rate:.2f} per second, "
                f"stops {latency:.2f} s late"
            )

    if args.home:
        found = await presets(ptz, token)

        if HOME_PRESET in found:
            await ptz.GotoPreset(
                {"ProfileToken": token, "PresetToken": found[HOME_PRESET]}
            )
            print(f"\nSent the camera back to '{HOME_PRESET}'.")

    if not results:
        return

    print(
        "\nPut these in config.yml under the camera's onvif section. A velocity\n"
        "that gives the same rate as another is the same motor speed; list each\n"
        "distinct speed once under autotracking.continuous.speeds.\n"
    )

    for velocity in args.velocity:
        rows = {axis: (r, lat) for v, axis, r, lat in results if v == velocity}

        if "pan" not in rows:
            continue

        pan_rate, pan_latency = rows["pan"]
        tilt_rate, tilt_latency = rows.get("tilt", (pan_rate, pan_latency))
        print(
            f"  emulated_relative_move:\n"
            f"    enabled: true\n"
            f"    velocity: {velocity}\n"
            f"    pan_rate: {pan_rate:.2f}\n"
            f"    tilt_rate: {tilt_rate:.2f}\n"
            f"    stop_latency: {max(pan_latency, tilt_latency):.2f}\n"
        )


def self_test() -> None:
    """Check the shift measurement on a made-up picture (no camera needed)."""
    rng = np.random.default_rng(1)
    scene = cv2.GaussianBlur(
        rng.integers(0, 255, (720, 2400), dtype=np.uint8), (0, 0), 2
    )
    scene = cv2.normalize(scene, None, 0, 255, cv2.NORM_MINMAX)
    before = scene[100:460, 400:1040]
    # the view goes 160 px right and 40 px up: half a half-width, 0.22 half-heights
    after = scene[60:420, 560:1200]
    shift = view_shift(before, after)
    assert shift is not None, "frames did not match"
    assert abs(shift[0] - 0.5) < 0.02 and abs(shift[1] - 40 / 180) < 0.02, shift
    print(f"self test passed: measured pan {shift[0]:.3f}, tilt {shift[1]:.3f}")


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument(
        "command", choices=["presets", "save-home", "calibrate", "self-test"]
    )
    parser.add_argument("camera", nargs="?", help="camera name from config.yml")
    parser.add_argument("--stream", help="go2rtc stream to look at (default <camera>_live)")
    parser.add_argument(
        "--velocity",
        type=float,
        nargs="+",
        default=[0.2, 0.35, 0.5, 1.0],
        help="ONVIF velocities to measure",
    )
    parser.add_argument("--short", type=float, default=0.3, help="short move, seconds")
    parser.add_argument("--long", type=float, default=0.8, help="long move, seconds")
    parser.add_argument(
        "--no-home",
        dest="home",
        action="store_false",
        help="do not go to the frigate_home preset afterwards",
    )
    args = parser.parse_args()

    if args.command == "self-test":
        self_test()
        return

    if not args.camera:
        parser.error("give the camera name, for example: calibrate cam_1")

    args.settings = camera_settings(args.camera)
    camera, ptz, token = await connect(args.settings)
    commands = {
        "presets": cmd_presets,
        "save-home": cmd_save_home,
        "calibrate": cmd_calibrate,
    }
    started = time.monotonic()

    try:
        await commands[args.command](ptz, token, args)
    finally:
        await camera.close()

    if args.command == "calibrate":
        print(f"Took {time.monotonic() - started:.0f} s.")


if __name__ == "__main__":
    asyncio.run(main())
