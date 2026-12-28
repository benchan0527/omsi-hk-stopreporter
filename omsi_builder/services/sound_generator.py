"""Audio processor for OMSI 2 StopReporter:
  - mode='GPS' (new split-language _A/_B/_C .mp3):
      Synthesizes sample-accurate 48kHz 16-bit stereo WAV aligned to GPShoilun*.osc's
      1.0s LED upward scroll ('滾動後播放'):
        [0.0s .. 1.0s]                  : 1.0s silence (Upward Scroll #1 -> Traditional Chinese)
        [1.0s .. 1.0s + d_A]            : Cantonese (_A.mp3), padded to exact integer Engsec
        [Engsec .. Engsec + 1.0s]       : 1.0s silence (Upward Scroll #2 -> English)
        [Engsec + 1.0s .. + d_B]        : English (_B.mp3), padded to exact EngEndsec = Engsec + Pthsec
        [EngEndsec .. EngEndsec + 1.0s] : 1.0s silence (Upward Scroll #3 -> Traditional Chinese)
        [EngEndsec + 1.0s .. + d_C]     : Putonghua (_C.mp3) + 0.25s tail (Chinese stays on screen)
      Updates stop.eng_sec / stop.pth_sec so HOF timing matches the WAV to the exact sample.
  - mode='CF' (old CF card single combined .WAV/.MP3):
      NO merging, NO 1.0s scroll padding, NO trimming or volume boost!
      Raw CF WAVs already start Cantonese at 0.0s, English at ~Engsec, Putonghua at ~EngEndsec
      ('向上滾動同時播放'). Copies .wav directly (or converts .mp3 1:1 to WAV).
"""
from __future__ import annotations

import math
import shutil
import subprocess
import tempfile
import wave
from pathlib import Path
from typing import Any

import imageio_ffmpeg

from .txt_parser import HANDRAIL_ID, HANDRAIL_ID_CF, HANDRAIL_ZH, ParsedStop

SAMPLE_RATE = 48000
CHANNELS = 2
SAMPLE_WIDTH = 2
FRAME_BYTES = CHANNELS * SAMPLE_WIDTH
SCROLL_SEC = 1.0


def _silence_pcm(seconds: float) -> bytes:
    frames = max(0, int(round(seconds * SAMPLE_RATE)))
    return b"\x00" * (frames * FRAME_BYTES)


def _write_pcm_wav(pcm: bytes, output_wav: Path) -> None:
    output_wav.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(output_wav), "wb") as wf:
        wf.setnchannels(CHANNELS)
        wf.setsampwidth(SAMPLE_WIDTH)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(pcm)


class SoundGenerator:
    def __init__(self, bin_dir: Path):
        self.bin_dir = bin_dir
        self.ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()

    def _find_audio_file(
        self,
        folder: Path,
        name: str,
        extra_roots: list[Path] | None = None,
    ) -> Path | None:
        if not name:
            return None
        roots: list[Path] = [folder]
        if extra_roots:
            for r in extra_roots:
                if r and r.exists() and r not in roots:
                    roots.append(r)
        if folder.name.isdigit() and folder.parent.exists() and folder.parent not in roots:
            roots.append(folder.parent)

        target_names = [name.lower()]
        if Path(name).suffix == "":
            target_names.extend([f"{name}.wav".lower(), f"{name}.mp3".lower()])
        target_set = set(target_names)

        for root in roots:
            for cand in target_names:
                direct = root / cand
                if direct.exists() and direct.is_file():
                    return direct
            for p in root.rglob("*"):
                if p.is_file() and p.name.lower() in target_set:
                    return p
        return None

    @staticmethod
    def _is_pcm_wav(path: Path) -> bool:
        try:
            with path.open("rb") as f:
                hdr = f.read(24)
            return len(hdr) >= 22 and hdr[0:4] == b"RIFF" and hdr[8:12] == b"WAVE" and int.from_bytes(hdr[20:22], "little") == 1
        except Exception:
            return False

    def _convert_1to1_wav(self, src: Path, dst: Path) -> None:
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.suffix.lower() == ".wav" and self._is_pcm_wav(src):
            shutil.copy2(src, dst)
            return
        subprocess.run(
            [
                self.ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                "-i", str(src),
                "-ar", str(SAMPLE_RATE), "-ac", str(CHANNELS), "-c:a", "pcm_s16le",
                str(dst),
            ],
            check=True,
            capture_output=True,
            text=True,
        )

    def _decode_trimmed_pcm(self, src: Path | None, trim: bool = True) -> tuple[bytes, float]:
        """Decode audio file to 48kHz 16-bit stereo PCM bytes, trimming 0.12s MP3 encoder
        dead-air when duration > 0.5s and boosting volume +12dB."""
        if src is None or src.name.lower() == "blank.mp3":
            return b"", 0.0

        with tempfile.TemporaryDirectory() as tmp:
            out_wav = Path(tmp) / "clip.wav"
            cmd = [self.ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", str(src)]
            if trim:
                af = "atrim=start=0.12,areverse,atrim=start=0.12,areverse,volume=12dB"
                cmd.extend(["-af", af])
            else:
                cmd.extend(["-af", "volume=12dB"])
            cmd.extend(["-ar", str(SAMPLE_RATE), "-ac", str(CHANNELS), "-c:a", "pcm_s16le", str(out_wav)])
            res = subprocess.run(cmd, capture_output=True, text=True)

            if res.returncode != 0 or not out_wav.exists() or out_wav.stat().st_size <= 44:
                cmd_fb = [
                    self.ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                    "-i", str(src),
                    "-af", "volume=12dB",
                    "-ar", str(SAMPLE_RATE), "-ac", str(CHANNELS), "-c:a", "pcm_s16le",
                    str(out_wav),
                ]
                subprocess.run(cmd_fb, check=True, capture_output=True, text=True)

            with wave.open(str(out_wav), "rb") as wf:
                nframes = wf.getnframes()
                pcm = wf.readframes(nframes)
            return pcm, nframes / float(SAMPLE_RATE)

    def _build_gps_aligned_wav(
        self,
        a_path: Path | None,
        b_path: Path | None,
        c_path: Path | None,
        output_wav: Path,
        max_chi_pages: int = 1,
        eng_need_scroll: bool = False,
    ) -> tuple[int, int]:
        """Synthesize a scroll-then-play GPS WAV aligned to integer (Engsec, Pthsec)."""
        pcm_a, d_a = self._decode_trimmed_pcm(a_path, trim=True)
        pcm_b, d_b = self._decode_trimmed_pcm(b_path, trim=True)
        pcm_c, d_c = self._decode_trimmed_pcm(c_path, trim=True)

        min_chi = 2 if max_chi_pages <= 1 else (5 if max_chi_pages == 2 else 7)
        min_eng = 5 if eng_need_scroll else 2

        eng_sec = max(math.ceil(SCROLL_SEC + d_a + 0.25), min_chi)
        pth_sec = max(
            math.ceil(SCROLL_SEC + d_b + 0.25),
            math.ceil(d_c + 0.6),
            min_chi,
            min_eng,
        )

        scroll_pad = _silence_pcm(SCROLL_SEC)

        # Phase 1: [0 .. 1.0s] upward scroll silence + Cantonese, padded to exact eng_sec
        phase1_target_bytes = eng_sec * SAMPLE_RATE * FRAME_BYTES
        phase1 = scroll_pad + pcm_a
        if len(phase1) < phase1_target_bytes:
            phase1 += b"\x00" * (phase1_target_bytes - len(phase1))
        else:
            phase1 = phase1[:phase1_target_bytes]

        # Phase 2: [Engsec .. Engsec+1.0s] upward scroll silence + English, padded to exact pth_sec
        phase2_target_bytes = pth_sec * SAMPLE_RATE * FRAME_BYTES
        phase2 = scroll_pad + pcm_b
        if len(phase2) < phase2_target_bytes:
            phase2 += b"\x00" * (phase2_target_bytes - len(phase2))
        else:
            phase2 = phase2[:phase2_target_bytes]

        # Phase 3: [EngEndsec .. EngEndsec+1.0s] upward scroll silence + Putonghua + 0.25s tail
        phase3 = scroll_pad + pcm_c + _silence_pcm(0.25)

        _write_pcm_wav(phase1 + phase2 + phase3, output_wav)
        return eng_sec, pth_sec

    def _build_single_clip_wav(self, clip_path: Path, output_wav: Path) -> tuple[int, int]:
        """Render a single-clip driver reminder (_分段收費.mp3 / _請調校八達通.mp3) cleanly."""
        pcm, d_clip = self._decode_trimmed_pcm(clip_path, trim=False)
        _write_pcm_wav(pcm + _silence_pcm(0.2), output_wav)
        target_sum = max(4, math.ceil(d_clip + 0.5))
        pth_sec = max(1, math.ceil((target_sum - 1) / 3.0))
        eng_sec = max(1, target_sum - 2 * pth_sec - 1)
        return eng_sec, pth_sec

    def generate_for_route(
        self,
        sections: dict[str, list[ParsedStop]],
        route_folder: Path | None,
        output_sound_dir: Path,
        mode: str = "GPS",
        extra_roots: list[Path] | None = None,
    ) -> dict[str, Any]:
        output_sound_dir.mkdir(parents=True, exist_ok=True)
        generated: list[str] = []
        copied_existing: list[str] = []
        errors: list[str] = []
        is_cf = mode.upper() == "CF"

        if route_folder is None or not route_folder.exists():
            return {"generated_count": 0, "copied_count": 0, "errors": ["No route audio folder provided"]}

        if is_cf:
            seen_cf: set[str] = set()
            for sec_key in ("Y", "Z"):
                stops = sections.get(sec_key, [])
                for idx, stop in enumerate(stops):
                    if not stop.main_audio:
                        continue
                    is_second_last = (idx == len(stops) - 1) and len(stops) >= 2 and not stop.is_welcome
                    out_name = f"{stop.stop_id(words=6, is_cf=True, is_second_last=is_second_last)}.wav"
                    if out_name in seen_cf:
                        continue
                    src = self._find_audio_file(route_folder, stop.main_audio, extra_roots=extra_roots)
                    if not src:
                        continue
                    try:
                        self._convert_1to1_wav(src, output_sound_dir / out_name)
                        seen_cf.add(out_name)
                        copied_existing.append(out_name)
                    except Exception as exc:
                        errors.append(f"{out_name}: {exc}")
            return {
                "mode": "CF",
                "generated_count": 0,
                "copied_count": len(copied_existing),
                "sample": copied_existing[:20],
                "errors": errors,
            }

        # GPS mode: sample-accurate scroll-then-play synthesis
        seen_outputs: set[str] = set()
        timing_cache: dict[str, tuple[int, int]] = {}

        for sec_key in ("Y", "Z"):
            stops = sections.get(sec_key, [])
            for idx, stop in enumerate(stops):
                if not stop.main_audio:
                    continue
                is_second_last = (idx == len(stops) - 1) and len(stops) >= 2 and not stop.is_welcome
                if stop.is_handrail or HANDRAIL_ZH in stop.main_audio:
                    out_name_6 = f"{HANDRAIL_ID}.wav"
                    out_name_8 = out_name_6
                else:
                    out_name_6 = f"{stop.stop_id(words=6, is_cf=False, is_second_last=is_second_last)}.wav"
                    out_name_8 = f"{stop.stop_id(words=8, is_cf=False, is_second_last=is_second_last)}.wav"

                if out_name_6 in timing_cache:
                    stop.eng_sec, stop.pth_sec = timing_cache[out_name_6]
                    if out_name_8 != out_name_6 and out_name_8 not in seen_outputs:
                        shutil.copy2(output_sound_dir / out_name_6, output_sound_dir / out_name_8)
                        seen_outputs.add(out_name_8)
                        generated.append(out_name_8)
                    continue

                main_p = self._find_audio_file(route_folder, stop.main_audio, extra_roots=extra_roots)
                if not main_p:
                    continue

                try:
                    out_path_6 = output_sound_dir / out_name_6
                    if stop.is_section_fare or stop.is_octopus_remind or stop.is_single_clip:
                        eng_sec, pth_sec = self._build_single_clip_wav(main_p, out_path_6)
                    else:
                        b_p = self._find_audio_file(route_folder, stop.b_audio, extra_roots=extra_roots)
                        c_p = self._find_audio_file(route_folder, stop.c_audio, extra_roots=extra_roots)
                        max_pages = max(len(stop.led_pages_6w), len(stop.led_pages_8w), 1)
                        eng_sec, pth_sec = self._build_gps_aligned_wav(
                            a_path=main_p,
                            b_path=b_p,
                            c_path=c_p,
                            output_wav=out_path_6,
                            max_chi_pages=max_pages,
                            eng_need_scroll=stop.eng_need_scroll,
                        )

                    stop.eng_sec = eng_sec
                    stop.pth_sec = pth_sec
                    timing_cache[out_name_6] = (eng_sec, pth_sec)
                    seen_outputs.add(out_name_6)
                    generated.append(out_name_6)

                    if out_name_8 != out_name_6 and out_name_8 not in seen_outputs:
                        shutil.copy2(out_path_6, output_sound_dir / out_name_8)
                        seen_outputs.add(out_name_8)
                        generated.append(out_name_8)
                except Exception as exc:
                    errors.append(f"{out_name_6}: {exc}")

        return {
            "mode": "GPS",
            "generated_count": len(generated),
            "copied_count": len(copied_existing),
            "sample": generated[:20],
            "errors": errors,
        }
