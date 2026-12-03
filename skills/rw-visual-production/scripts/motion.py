"""Portable motion arithmetic. The CLI writes JSON to stdout only."""

import argparse
import json
import math
from numbers import Real


def _finite(value, name):
    if isinstance(value, bool) or not isinstance(value, Real):
        raise ValueError(f"{name} must be a finite number")
    try:
        number = float(value)
    except OverflowError as error:
        raise ValueError(f"{name} exceeds numeric range") from error
    if not math.isfinite(number):
        raise ValueError(f"{name} must be a finite number")
    return number


def smootherstep(progress):
    progress = min(1.0, max(0.0, _finite(progress, "progress")))
    value = progress ** 3 * (progress * (6 * progress - 15) + 10)
    return min(1.0, max(0.0, value))


def transition_value(time, start, duration, initial, final, easing="smootherstep"):
    time = _finite(time, "time")
    start = _finite(start, "start")
    duration = _finite(duration, "duration")
    initial = _finite(initial, "initial")
    final = _finite(final, "final")
    if duration <= 0:
        raise ValueError("duration must be positive")
    if easing not in {"linear", "smootherstep"}:
        raise ValueError("unsupported easing")
    progress = min(1.0, max(0.0, (time - start) / duration))
    if easing == "smootherstep":
        progress = smootherstep(progress)
    # Weighted interpolation also supports descending transitions.
    return initial * (1 - progress) + final * progress


def push_in(local_time, amplitude, time_constant):
    local_time = _finite(local_time, "local_time")
    amplitude = _finite(amplitude, "amplitude")
    time_constant = _finite(time_constant, "time_constant")
    if amplitude < 0 or time_constant <= 0:
        raise ValueError("amplitude must be nonnegative and time_constant positive")
    return 1 + amplitude * (-math.expm1(-max(0.0, local_time) / time_constant))


def float_offset(time, amplitude, angular_frequency, phase_offset=0):
    time = _finite(time, "time")
    amplitude = _finite(amplitude, "amplitude")
    angular_frequency = _finite(angular_frequency, "angular_frequency")
    phase_offset = _finite(phase_offset, "phase_offset")
    angle = time * angular_frequency + phase_offset
    if not math.isfinite(angle):
        raise ValueError("oscillation angle exceeds numeric range")
    return amplitude * math.sin(angle)


def frame_time(frame, fps, source_start=0):
    if isinstance(frame, bool) or not isinstance(frame, int) or frame < 0:
        raise ValueError("frame must be a nonnegative integer")
    fps = _finite(fps, "fps")
    source_start = _finite(source_start, "source_start")
    if fps <= 0 or source_start < 0:
        raise ValueError("fps must be positive and source_start nonnegative")
    try:
        local_time = frame / fps
    except OverflowError as error:
        raise ValueError("frame time exceeds numeric range") from error
    source_time = source_start + local_time
    if not math.isfinite(source_time):
        raise ValueError("mapped time exceeds numeric range")
    return {"frame": frame, "local_time": local_time, "source_time": source_time}


def sample_motion(frames, fps, source_start, start, duration, initial, final, easing="smootherstep"):
    if not frames:
        raise ValueError("at least one frame is required")
    samples = []
    for frame in frames:
        row = frame_time(frame, fps, source_start)
        row["value"] = transition_value(row["local_time"], start, duration, initial, final, easing)
        samples.append(row)
    return {
        "scope": "motion_numbers_only",
        "fps": fps,
        "source_start": source_start,
        "easing": easing,
        "samples": samples,
        "media_observed": False,
        "user_acceptance": "unassigned",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    sample = commands.add_parser("sample", help="sample one transition by frame number")
    sample.add_argument("--fps", type=float, required=True)
    sample.add_argument("--frames", required=True, help="comma-separated zero-based frame numbers")
    sample.add_argument("--source-start", type=float, default=0)
    sample.add_argument("--start", type=float, required=True)
    sample.add_argument("--duration", type=float, required=True)
    sample.add_argument("--initial", type=float, required=True)
    sample.add_argument("--final", type=float, required=True)
    sample.add_argument("--easing", choices=["linear", "smootherstep"], default="smootherstep")
    args = parser.parse_args()
    try:
        frames = [int(value.strip()) for value in args.frames.split(",")]
        result = sample_motion(frames, args.fps, args.source_start, args.start,
                               args.duration, args.initial, args.final, args.easing)
    except (ValueError, OverflowError) as error:
        parser.error(str(error))
    print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))


if __name__ == "__main__":
    main()
