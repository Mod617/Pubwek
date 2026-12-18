#!/bin/bash
# Rend un épisode de la série : bash run_ep.sh A1   (A1..A5, B1..B4, C1..C3)
# Les clips (clip*.webm, promo.webm) ne sont pas versionnés : les placer dans compo/.
set -e
S="$(cd "$(dirname "$0")" && pwd)"
P="$(dirname "$S")"
K=$1
mkdir -p "$S/out"
cd "$S/compo" && python3 build_series.py ep_$K.json ep_$K.html "$S/out/tl_$K.json"
cd "$S/out"
python3 -I "$S/audio_series.py" tl_$K.json music_$K.wav sfx_$K.wav
ffmpeg -y -loglevel error -i music_$K.wav -i sfx_$K.wav -filter_complex "[0]volume=0.75[m];[1]volume=0.55[s];[m][s]amix=inputs=2:normalize=0" mix_$K.wav
node "$P/render.js" "$S/compo/ep_$K.html" tl_$K.json video_$K.mp4
bash "$P/master.sh" video_$K.mp4 mix_$K.wav pubwek_serie_$K
