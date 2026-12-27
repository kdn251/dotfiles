#!/usr/bin/env bash
set -eu
folder="$HOME/Videos/screen-recordings"
unit=waybar-screen-recorder
state="$XDG_RUNTIME_DIR/$unit/info"

# The transient service owns the runtime directory, even across bar reloads.
if [[ $1 == capture ]]; then
    printf '%s\n' "$2" > "$state"
    shift 2
    exec wf-recorder "$@"
fi

if [[ $1 == status ]]; then
    if [[ -f $state ]]; then
        mode=$(<"$state")
        seconds=$(( $(date +%s) - $(stat -c %Y "$state" || date +%s) ))
        # Alternate only the camera color on Waybar's one-second status poll.
        camera_color="#ff4040"
        if (( seconds % 2 )); then camera_color="#832b32"; fi
        printf '{"text":"<span foreground=\\"%s\\"></span> REC %02d:%02d","class":"active","tooltip":"Recording · %s\\nClick to stop and save\\nRight-click to open recordings"}\n' "$camera_color" "$((seconds/60))" "$((seconds%60))" "$mode"
    else
        echo '{"text":"","class":"idle","tooltip":"Record full screen\nClick to choose audio and start\nRight-click to open recordings"}'
    fi
    exit
fi

mkdir -p "$folder"
if [[ $1 == open ]]; then
    exec xdg-open "$folder"
fi
if [[ $1 != click ]]; then exit 2; fi
if [[ -f $state ]]; then
    exec systemctl --user stop "$unit.service"
fi

output=$(hyprctl -j monitors | jq -er '.[] | select(.focused) | .name') || {
    notify-send -u critical "Screen recorder" "Could not identify the focused display."
    exit 1
}
choice=$(printf '%s\n' "No audio" "Microphone" "Computer audio" "Open recordings folder" |
    fuzzel --dmenu --index --anchor=top-right --layer=overlay --x-margin=12 --y-margin=7 \
        --lines=4 --width=30 --prompt="Record full screen  " --no-icons) || exit 0
audio=()
case "$choice" in
    0) mode="No audio" ;;
    1) mode="Microphone"; source_name=$(pactl get-default-source || true) ;;
    2) mode="Computer audio"; source_name="$(pactl get-default-sink || true).monitor" ;;
    3) exec xdg-open "$folder" ;;
    *) exit ;;
esac
if [[ $choice != 0 ]]; then
    if [[ -z $source_name || ( $choice == 1 && $source_name == *.monitor ) ]] ||
       [[ $(LC_ALL=C pactl get-source-mute "$source_name") != "Mute: no" ]]; then
        notify-send -u critical "Screen recorder" "$mode is muted or unavailable. Check your audio settings."
        exit 1
    fi
    audio=("--audio=$source_name" -C aac)
fi

# Let the menu disappear before the first frame. SIGINT finalizes the MP4.
sleep 0.3
file="$folder/Screen $(date '+%Y-%m-%d %H-%M-%S-%3N').mp4"
if systemd-run --user --quiet --collect --wait --unit="$unit" \
    -p RuntimeDirectory="$unit" -p KillSignal=SIGINT -p PartOf=graphical-session.target \
    --setenv=WAYLAND_DISPLAY="$WAYLAND_DISPLAY" /bin/bash "$0" capture "$mode" \
    -o "$output" -c h264_vaapi -d /dev/dri/renderD128 -r 30 "${audio[@]}" -f "$file" &&
    ffprobe -v error -show_entries stream=codec_type -of csv=p=0 "$file" | grep -qx video; then
    notify-send "Screen recording saved" "$file"
else
    notify-send -u critical "Screen recording failed" "Check the recording folder and journalctl --user -u $unit."
fi
