import os
import subprocess
import tempfile
from datetime import timedelta
from pathlib import Path
import shutil
from typing import Optional

import streamlit as st

# -----------------------------
# Helpers
# -----------------------------

def run(cmd):
    """Run a shell command; show output; raise on error."""
    st.write("`$ " + " ".join(cmd) + "`")
    result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    out = result.stdout.decode(errors="ignore")
    if result.returncode != 0:
        st.error(out)
        raise RuntimeError("Command failed")
    return out

def hhmmss(seconds: float) -> str:
    """Format seconds -> HH:MM:SS.mmm"""
    if seconds < 0:
        seconds = 0
    td = timedelta(seconds=round(seconds, 3))
    s = str(td)
    if "." not in s:
        s += ".000"
    if s.count(":") == 1:
        s = "0:" + s
    if s.count(":") == 2 and len(s.split(":")[0]) == 1:
        s = "0" + s
    parts = s.split(".")
    ms = parts[1][:3].ljust(3, "0")
    h, m, sec = parts[0].split(":")
    return f"{int(h):02d}:{int(m):02d}:{int(float(sec)):02d}.{ms}"

def probe_duration(input_path: str) -> float:
    """Get duration in seconds via ffprobe."""
    out = run([
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", input_path
    ])
    return float(out.strip())

def build_segments(total: float, seg_len: float, overlap: float,
                   start_offset: float = 0.0, end_limit: Optional[float] = None):
    """
    Return list of (start, end) with overlap.
    Next start = prev_start + (seg_len - overlap).
    """
    if end_limit is None or end_limit > total:
        end_limit = total
    segments = []
    start = max(0.0, start_offset)
    step = max(0.01, seg_len - overlap)
    while start < end_limit - 1e-6:
        end = min(start + seg_len, end_limit)
        segments.append((start, end))
        start += step
    return segments

def cut_segment(input_path: str, out_path: str, ss: float, to: float,
                mode: str, vcodec: str, acodec: str):
    """Cut AV segment."""
    ss_str = hhmmss(ss)
    to_str = hhmmss(to)
    duration = max(0.0, to - ss)
    if mode == "fast":
        cmd = ["ffmpeg", "-y", "-ss", ss_str, "-i", input_path,
               "-t", f"{duration:.3f}", "-c", "copy", out_path]
    else:
        cmd = ["ffmpeg", "-y", "-ss", ss_str, "-to", to_str, "-i", input_path,
               "-c:v", vcodec, "-c:a", acodec, out_path]
    run(cmd)

def extract_audio(input_path: str, out_path: str, ss: float, to: float,
                  mode: str, acodec: str):
    """Extract audio-only segment."""
    ss_str = hhmmss(ss)
    to_str = hhmmss(to)
    duration = max(0.0, to - ss)
    if mode == "fast":
        cmd = ["ffmpeg", "-y", "-ss", ss_str, "-i", input_path,
               "-t", f"{duration:.3f}", "-vn", "-c:a", "copy", out_path]
    else:
        cmd = ["ffmpeg", "-y", "-ss", ss_str, "-to", to_str, "-i", input_path,
               "-vn", "-c:a", acodec, out_path]
    run(cmd)

def extract_video_muted(input_path: str, out_path: str, ss: float, to: float,
                        mode: str, vcodec: str):
    """Extract video-only (muted) segment."""
    ss_str = hhmmss(ss)
    to_str = hhmmss(to)
    duration = max(0.0, to - ss)
    if mode == "fast":
        cmd = ["ffmpeg", "-y", "-ss", ss_str, "-i", input_path,
               "-t", f"{duration:.3f}", "-an", "-c:v", "copy", out_path]
    else:
        cmd = ["ffmpeg", "-y", "-ss", ss_str, "-to", to_str, "-i", input_path,
               "-an", "-c:v", vcodec, out_path]
    run(cmd)

# -----------------------------
# UI
# -----------------------------

st.set_page_config(page_title="Video Slicer with Overlap", layout="centered")
st.title("🎬 Video Slicer with Overlap")
st.caption("Нарезка видео на кусочки с перекрытием + экспорт аудио и/или беззвучного видео. Требуется установленный FFmpeg.")

uploaded = st.file_uploader("Загрузите видео файл",
                            type=["mp4", "mov", "mkv", "webm", "avi", "m4v"])

colA, colB = st.columns(2)
with colA:
    seg_len = st.number_input("Длина сегмента (сек)", min_value=1.0, max_value=600.0, value=28.0, step=1.0)
    overlap = st.number_input("Перекрытие (сек)", min_value=0.0, max_value=59.0, value=2.0, step=0.5)
    start_offset = st.number_input("Начать с (сек)", min_value=0.0, value=0.0, step=0.5)
with colB:
    end_custom = st.text_input("Остановиться на (сек) — опционально", value="")
    mode = st.radio("Режим нарезки", ["accurate", "fast"], index=0,
                    help="accurate: точная нарезка (перекодирование), fast: быстрый copy (по ключ-кадрам)")
    vcodec = st.text_input("Видео-кодек (accurate)", value="libx264")
    acodec = st.text_input("Аудио-кодек (accurate)", value="aac")

colC, colD = st.columns(2)
with colC:
    make_audio = st.checkbox("Экспортировать АУДИО сегменты", value=True)
    audio_ext = st.selectbox("Формат аудио", ["mp3", "m4a", "aac", "wav"], index=0)
with colD:
    make_video = st.checkbox("Экспортировать ВИДЕО сегменты", value=True)
    video_ext = st.selectbox("Формат видео", ["mp4", "mkv", "mov", "webm"], index=0)

# Базовое имя больше не используется для файлов (по твоему запросу имена простые)
_ = st.text_input("Базовое имя для файлов (игнорируется при простых именах)", value="segment")
run_btn = st.button("🚀 Нарезать")

if uploaded and run_btn:
    # Временная рабочая директория
    workdir = Path(tempfile.mkdtemp(prefix="slicer_"))
    in_path = workdir / uploaded.name
    with open(in_path, "wb") as f:
        f.write(uploaded.getbuffer())

    st.success(f"Файл сохранён: {in_path}")

    # Длительность
    total = probe_duration(str(in_path))
    st.info(f"Длительность: {total:.3f} сек ({hhmmss(total)})")

    # Построить сегменты
    end_limit = None
    if end_custom.strip():
        try:
            end_limit = float(end_custom)
        except ValueError:
            st.warning("Не удалось распознать значение 'Остановиться на'. Игнорирую.")

    segs = build_segments(total, seg_len, overlap, start_offset=start_offset, end_limit=end_limit)

    if not segs:
        st.warning("Сегменты отсутствуют — проверьте параметры.")
    else:
        st.write(f"Будет создано сегментов: **{len(segs)}**")
        st.dataframe(
            {
                "#": list(range(1, len(segs)+1)),
                "start": [round(s, 3) for s, _ in segs],
                "end": [round(e, 3) for _, e in segs],
                "HH:MM:SS": [f"{hhmmss(s)} → {hhmmss(e)}" for s, e in segs],
            }
        )

        outdir = workdir / "out"
        outdir.mkdir(exist_ok=True)

        created_files = []
        for i, (s, e) in enumerate(segs, start=1):
            # Простые имена: video 1, audio 1, ...
            if make_video:
                v_out = outdir / f"video {i}.{video_ext}"
                try:
                    cut_segment(str(in_path), str(v_out), s, e, mode, vcodec, acodec)
                except Exception as ex:
                    st.error(f"Ошибка видео сегмента {i}: {ex}")
                else:
                    created_files.append(v_out)

            if make_audio:
                a_out = outdir / f"audio {i}.{audio_ext}"
                try:
                    extract_audio(str(in_path), str(a_out), s, e, mode, acodec)
                except Exception as ex:
                    st.error(f"Ошибка аудио сегмента {i}: {ex}")
                else:
                    created_files.append(a_out)

        if created_files:
            st.success(f"Готово! Создано файлов: {len(created_files)}")

            # ZIP с результатами
            zip_path = workdir / "segments.zip"
            with tempfile.TemporaryDirectory() as tmpz:
                tmpdir = Path(tmpz)
                copy_root = tmpdir / "results"
                shutil.copytree(outdir, copy_root)
                shutil.make_archive(str(zip_path.with_suffix('')), 'zip', tmpdir, "results")

            with open(zip_path, "rb") as f:
                st.download_button(
                    label="⬇️ Скачать ZIP со всеми сегментами",
                    data=f.read(),
                    file_name=zip_path.name,
                    mime="application/zip",
                )

            st.write("Примеры созданных файлов:")
            for p in sorted(created_files)[:6]:
                st.write("•", p.name)

st.markdown(
    """
---
**Как это работает**

- Сегменты длиной *L* с перекрытием *O*: следующий старт = предыдущий старт + (L − O).
- Режимы:
  - **accurate** — точная обрезка (перекодирование).
  - **fast** — без перекодирования (copy), режет по ключ-кадрам (возможны сдвиги).
- Можно экспортировать аудио отдельно и видео без звука.

**Требования**: установленный FFmpeg (ffmpeg, ffprobe в PATH).
"""
)
