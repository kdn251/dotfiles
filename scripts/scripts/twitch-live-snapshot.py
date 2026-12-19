#!/usr/bin/env python3
"""Download a fixed snapshot of a channel's current Twitch VOD, never tail live.
Usage: twitch-live-snapshot.py jynxzi [--quality best] [--output-dir DIR]
Requires Python requests, yt_dlp and ffmpeg. Twitch must expose a current VOD.
"""
import argparse
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import threading
import time
from urllib.parse import urljoin

import requests
import yt_dlp


def freeze_playlist(text, base_url):
    if '#EXTM3U' not in text or '#EXT-X-STREAM-INF' in text:
        raise ValueError('Expected a media playlist, not a master playlist')
    lines = []
    duration = 0.0
    count = 0
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith(('#EXT-X-ENDLIST', '#EXT-X-PLAYLIST-TYPE',
                                       '#EXT-X-PRELOAD-HINT', '#EXT-X-RENDITION-REPORT')):
            continue
        if line.startswith('#EXTINF:'):
            duration += float(line.split(':', 1)[1].split(',')[0])
            count += 1
        if line.startswith('#'):
            line = re.sub(r'URI="([^"]+)"', lambda m: 'URI="' + urljoin(base_url, m[1]) + '"', line)
        else:
            line = urljoin(base_url, line)
        lines.append(line)
    if not count:
        raise ValueError('No complete VOD segments are available yet')
    # Require the beginning; a rolling live playlist is not a full VOD snapshot.
    sequence = re.search(r'^#EXT-X-MEDIA-SEQUENCE:(\d+)', text, re.M)
    if sequence and int(sequence[1]) != 0:
        raise ValueError('Playlist no longer starts at the beginning')
    return '\n'.join(lines + ['#EXT-X-ENDLIST', '']), duration, count


def trim_playlist(playlist, skip, expected_start):
    """Keep complete segments after the prior snapshot's exact segment boundary."""
    if '#EXT-X-BYTERANGE' in playlist:
        raise ValueError('Byte-range playlists are not supported for incremental downloads')
    headers, pending, kept = [], [], []
    state = {}
    index = 0
    elapsed = 0.0
    segment_duration = 0.0
    started = False
    for line in playlist.splitlines():
        if not line or line == '#EXT-X-ENDLIST':
            continue
        if line.startswith(('#EXT-X-KEY:', '#EXT-X-MAP:')):
            state[line.split(':', 1)[0]] = line
            if index >= skip:
                pending.append(line)
        elif line.startswith(('#EXTM3U', '#EXT-X-VERSION:', '#EXT-X-TARGETDURATION:',
                              '#EXT-X-INDEPENDENT-SEGMENTS')):
            headers.append(line)
        elif line.startswith('#EXT-X-MEDIA-SEQUENCE:'):
            continue
        elif line.startswith('#'):
            pending.append(line)
            if line.startswith('#EXTINF:'):
                segment_duration = float(line.split(':', 1)[1].split(',')[0])
        else:
            if index >= skip:
                if not started:
                    if abs(elapsed - expected_start) > 0.1:
                        raise ValueError('VOD segment boundaries changed since the previous snapshot')
                    kept.extend(state.values())
                    started = True
                kept.extend(pending)
                kept.append(line)
            else:
                elapsed += segment_duration
            pending = []
            index += 1
    if skip > index:
        raise ValueError('Current VOD is shorter than the previous snapshot')
    if not started:
        return None
    return '\n'.join(headers + [f'#EXT-X-MEDIA-SEQUENCE:{skip}'] + kept + ['#EXT-X-ENDLIST', ''])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('channel')
    parser.add_argument('--quality', default='best', help='yt-dlp format selector, default best')
    parser.add_argument('--output-dir', type=Path, default=Path.home() / 'Videos/twitch-snapshots')
    parser.add_argument('--new-only', action='store_true', help='Continue the latest completed snapshot of this channel')
    args = parser.parse_args()
    channel = args.channel.lower()
    if not re.fullmatch(r'[a-z0-9_]{1,25}', channel):
        parser.error('Use a Twitch channel name')
    directory = args.output_dir.expanduser().resolve()
    directory.mkdir(parents=True, exist_ok=True)
    previous = None
    if args.new_only:
        records = []
        for path in directory.glob('*.json'):
            record = json.loads(path.read_text())
            if record.get('channel') == channel and record.get('status') == 'complete' and Path(record.get('output', '')).is_file():
                records.append(record)
        if not records:
            raise RuntimeError('No completed snapshot found to continue')
        previous = max(records, key=lambda r: r['snapshot_utc'])
        vod = previous['vod_id']
    else:
        response = requests.post('https://gql.twitch.tv/gql',
            headers={'Client-ID': 'kimne78kx3ncx6brgo4mv6wki5h1ko'},
            json={'query': 'query { user(login: "' + channel + '") { stream { id createdAt archiveVideo { id } } } }'}, timeout=30)
        response.raise_for_status()
        data = response.json()
        user = (data.get('data') or {}).get('user') or {}
        stream = user.get('stream')
        if not stream:
            raise RuntimeError('Channel is offline or its live metadata is unavailable')
        vod = (stream.get('archiveVideo') or {}).get('id')
        if not vod:
            raise RuntimeError('Twitch has not exposed an in-progress VOD for this stream')
    with yt_dlp.YoutubeDL({'quiet': True, 'format': args.quality}) as ydl:
        info = ydl.extract_info('https://www.twitch.tv/videos/' + vod, download=False)
    if info.get('protocol') != 'm3u8_native':
        raise RuntimeError('Selected format is not a single HLS stream')
    response = requests.get(info['url'], timeout=30)
    response.raise_for_status()
    playlist, duration, count = freeze_playlist(response.text, response.url)
    start_seconds = 0.0
    start_segment = 0
    if previous:
        start_segment = previous.get('end_segment', previous['segments'])
        start_seconds = previous.get('end_seconds', previous['duration_seconds'])
        playlist = trim_playlist(playlist, start_segment, start_seconds)
        if playlist is None:
            print('No new complete segments are available.', flush=True)
            return
    cutoff = datetime.now(timezone.utc)
    name = f'{channel} - {vod} - snapshot-{cutoff:%Y%m%dT%H%M%SZ}'
    directory = args.output_dir.expanduser().resolve()
    directory.mkdir(parents=True, exist_ok=True)
    status_path = directory / (name + '.json')
    status = {'start_segment': start_segment, 'end_segment': count,
              'start_seconds': start_seconds, 'end_seconds': duration,
              'channel': channel, 'vod_id': vod, 'title': info.get('title'),
              'snapshot_utc': cutoff.isoformat(), 'duration_seconds': duration - start_seconds,
              'segments': count - start_segment, 'quality': info.get('format_id'), 'status': 'downloading',
              'output': str(directory / (name + '.mp4'))}
    def save_status():
        status_path.write_text(json.dumps(status, indent=2) + '\n')
    save_status()
    print(json.dumps(status, indent=2), flush=True)
    payload = playlist.encode()
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path != '/snapshot.m3u8':
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header('Content-Type', 'application/vnd.apple.mpegurl')
            self.send_header('Content-Length', str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
        def log_message(self, *args):
            pass
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    last = [0.0]
    def progress(event):
        if time.monotonic() - last[0] > 20 or event['status'] == 'finished':
            last[0] = time.monotonic()
            print(f"{event['status']}: {event.get('fragment_index', '?')}/{event.get('fragment_count', count)} segments, {event.get('downloaded_bytes', 0) / 1024**2:.0f} MiB", flush=True)
    try:
        options = {'quiet': True, 'noprogress': True, 'concurrent_fragment_downloads': 8,
                   'retries': 10, 'fragment_retries': 10, 'skip_unavailable_fragments': False,
                   'outtmpl': str(directory / (name + '.%(ext)s')),
                   'progress_hooks': [progress],
                   'postprocessors': [{'key': 'FFmpegVideoRemuxer', 'preferedformat': 'mp4'}]}
        with yt_dlp.YoutubeDL(options) as ydl:
            ydl.process_info({'id': vod, 'title': name, 'ext': 'ts',
                'url': f'http://127.0.0.1:{server.server_port}/snapshot.m3u8',
                'protocol': 'm3u8_native', 'is_live': False})
        if not Path(status['output']).is_file():
            raise RuntimeError('Expected MP4 was not produced')
        status['status'] = 'complete'
        print('Complete: ' + status['output'], flush=True)
    except BaseException:
        status['status'] = 'failed'
        raise
    finally:
        save_status()
        server.shutdown()
        server.server_close()


if __name__ == '__main__':
    main()
