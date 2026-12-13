"""Smoke-test every Heshbil Kokoro voice in Standard and Streaming modes.

Run from the Heshmat project root after installing the voice integration:
  .venv\\Scripts\\python.exe test_kokoro_voices.py
Optional:
  .venv\\Scripts\\python.exe test_kokoro_voices.py --model light
"""
from __future__ import annotations
import argparse
import os
from pathlib import Path
from kokoro_engine import KokoroEngine, VOICE_CHOICES, DEFAULT_CPU_PROFILE


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", choices=("standard", "light"), default="standard")
    parser.add_argument("--skip-stream", action="store_true")
    args = parser.parse_args()

    heshbil_dir = Path(os.environ.get("HESHBIL_DATA_DIR", Path.home() / ".heshbil_reader"))
    heshmat_dir = Path(os.environ.get("HESHMAT_DATA_DIR", Path.home() / ".heshmat"))
    engine = KokoroEngine(heshbil_dir, heshmat_dir)
    engine.configure(args.model, DEFAULT_CPU_PROFILE)
    status = engine.status()
    if not status["model_ready"]:
        print(f"FAIL: Required {args.model} model/voice files were not found in {status['voices_path']}")
        return 2
    if not status["python_ready"]:
        print("FAIL: kokoro_onnx, onnxruntime, and numpy were not found in a supported Python environment.")
        return 3

    failures = []
    try:
        for choice in VOICE_CHOICES:
            if choice["engine"] != "kokoro":
                continue
            voice, lang = choice["voice"], choice["lang"]
            try:
                samples, rate = engine.synthesize("This is a short voice test.", voice, 1.0, lang)
                if len(samples) <= 0 or rate <= 0:
                    raise RuntimeError("Standard mode returned empty audio.")
                print(f"PASS Standard: {choice['name']} ({len(samples)} samples at {rate} Hz)")
            except Exception as exc:
                failures.append((choice["name"], "Standard", str(exc)))
                print(f"FAIL Standard: {choice['name']}: {exc}")
                continue
            if not args.skip_stream:
                try:
                    batches = list(engine.synthesize_stream("This is a short voice test.", voice, 1.0, lang))
                    if not batches or not any(len(audio) for audio, _rate in batches):
                        raise RuntimeError("Streaming mode returned no audio batches.")
                    print(f"PASS Streaming: {choice['name']} ({len(batches)} audio batches)")
                except Exception as exc:
                    failures.append((choice["name"], "Streaming", str(exc)))
                    print(f"FAIL Streaming: {choice['name']}: {exc}")
    finally:
        engine.shutdown()

    print(f"\nTested {sum(1 for v in VOICE_CHOICES if v['engine']=='kokoro')} Kokoro voices.")
    if failures:
        print(f"{len(failures)} test(s) failed.")
        return 1
    print("All requested Kokoro voice smoke tests passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
