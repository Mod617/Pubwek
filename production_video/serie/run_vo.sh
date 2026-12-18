#!/bin/bash
# Version voix off d'un épisode : bash run_vo.sh A2   (voix dans voix/A2_accroche.wav et voix/A2_suite.wav)
# Le décalage de la suite et la durée viennent de compo/episodes_vo.py.
set -e
S="$(cd "$(dirname "$0")" && pwd)"; P="$(dirname "$S")"; K=$1
cd "$S/compo" && python3 episodes_vo.py $K > /dev/null
read SUITE END < <(python3 -c "
import json,contextlib,io,sys
sys.argv=['x']
with contextlib.redirect_stdout(io.StringIO()):
    import episodes_vo as V
v=V.VO['$K'];print(v['suite'],v['end'])")
HOOK=$(ffprobe -v error -show_entries format=duration -of csv=p=0 "$S/voix/${K}_accroche.wav")
mkdir -p "$S/out"; cd "$S/compo" && python3 build_series.py ep_${K}_vo.json ep_${K}_vo.html "$S/out/tl_${K}_vo.json"
cd "$S/out"
F=$(cd "$S/compo" && python3 -c "
import contextlib,io,sys
sys.argv=['x']
with contextlib.redirect_stdout(io.StringIO()):
    import episodes_vo as V
print(V.vo_filter('$K'))")
ffmpeg -v error -y -i "$S/voix/${K}_accroche.wav" -i "$S/voix/${K}_suite.wav" -filter_complex "$F" -map "[o]" vo_$K.wav
python3 -I "$S/audio_series.py" tl_${K}_vo.json music_${K}_vo.wav sfx_${K}_vo.wav
bash "$P/mix_vo.sh" vo_$K.wav music_${K}_vo.wav sfx_${K}_vo.wav mixv_$K.wav $END
HE=$(python3 -c "print(round($HOOK+0.15,2))")
ffmpeg -v error -y -i mixv_$K.wav -af "volume=volume='if(lt(t,$HE),1.45,1)':eval=frame,alimiter=limit=0.95" mix_${K}_vo.wav
node "$P/render.js" "$S/compo/ep_${K}_vo.html" tl_${K}_vo.json video_${K}_vo.mp4
bash "$P/master.sh" video_${K}_vo.mp4 mix_${K}_vo.wav pubwek_serie_${K}_voix
rm -f pubwek_serie_${K}_voix.norm.wav
