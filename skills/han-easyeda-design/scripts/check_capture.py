"""Check for visible changes within a recorded canvas, not the surrounding desktop."""
import argparse
import json
import math
from pathlib import Path
import shutil
import subprocess

WIDTH, HEIGHT, FPS = 128, 72, 4
SIZE = WIDTH * HEIGHT


def sample_command(ffmpeg, video, roi, start, end):
    left, top, right, bottom = roi
    if not (0 <= left < right <= 1 and 0 <= top < bottom <= 1):
        raise ValueError('ROI must be normalized left top right bottom inside the video')
    if not (0 <= start < end and 1 <= end-start <= 60):
        raise ValueError('each expected movement window must be 1 to 60 seconds')
    filt = (f'fps={FPS},crop=iw*{right-left:.8f}:ih*{bottom-top:.8f}:'
            f'iw*{left:.8f}:ih*{top:.8f},scale={WIDTH}:{HEIGHT}:flags=area,format=gray')
    return [ffmpeg, '-nostdin','-v','error','-xerror','-protocol_whitelist','file,pipe',
            '-ss',str(start),'-i',str(video),'-map','0:v:0','-an','-sn','-dn',
            '-t',str(end-start),'-vf',filt,'-frames:v',str(math.ceil((end-start)*FPS)),
            '-f','rawvideo','-pix_fmt','gray','pipe:1']


def evaluate(raw, start, end, threshold=.01):
    if not (0 < threshold <= 1) or len(raw)%SIZE:
        raise ValueError('bad change threshold or truncated pixels')
    frames = [raw[i:i+SIZE] for i in range(0,len(raw),SIZE)]
    needed = math.floor((end-start)*FPS)
    # Compare to the first sample for slow pans, and to the previous sample for transitions.
    def changed(a,b):
        return sum(abs(x-y)>=16 for x,y in zip(a,b))/SIZE
    diffs = [max(changed(frame,frames[0]),changed(frame,frames[i-1]))
             for i,frame in enumerate(frames) if i]
    peak = max(diffs,default=0)
    state = 'change_observed' if peak>=threshold else 'no_visible_change'
    if len(frames)<max(2,needed):
        state='insufficient_frames'
    return dict(start=start,end=end,status=state,samples=len(frames),
                peak_fraction=round(peak,6),
                peak_sample_s=start+(diffs.index(peak)+1)/FPS if diffs else None)


def check(video, roi, windows, threshold=.01, ffmpeg=None):
    video = Path(video).resolve(strict=True)
    if not video.is_file() or video.suffix.lower() not in {'.mp4','.mkv','.mov','.webm'}:
        raise ValueError('expected local .mp4/.mkv/.mov/.webm')
    if not windows or not (0 < threshold <= 1):
        raise ValueError('need expected motion windows and threshold in (0,1]')
    ffmpeg = ffmpeg or shutil.which('ffmpeg')
    if not ffmpeg:
        import imageio_ffmpeg
        ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    rows=[]
    for start,end in windows:
        args=sample_command(ffmpeg,video,roi,start,end)
        proc=subprocess.run(args,capture_output=True,timeout=120)
        if proc.returncode:
            raise ValueError('decode failed: '+proc.stderr.decode('utf-8','replace')[:240])
        rows.append(evaluate(proc.stdout,start,end,threshold))
    return dict(video=video.name,roi=roi,fps=FPS,threshold=threshold,windows=rows,
                status='change_observed' if all(w['status']=='change_observed' for w in rows) else 'review')


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('video',type=Path)
    p.add_argument('--roi',nargs=4,type=float,required=True,metavar=('LEFT','TOP','RIGHT','BOTTOM'))
    p.add_argument('--window',nargs=2,type=float,action='append',required=True,metavar=('START','END'))
    p.add_argument('--threshold',type=float,default=.01,help='changed fraction in (0,1] for screening only')
    p.add_argument('--ffmpeg')
    args=p.parse_args()
    try:
        report=check(args.video,args.roi,args.window,args.threshold,args.ffmpeg)
    except (ImportError,ValueError,OSError,subprocess.SubprocessError) as exc:
        print(json.dumps({'status':'invalid','reason':str(exc)},ensure_ascii=False))
        return 2
    print(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False))
    return int(report['status']!='change_observed')


if __name__=='__main__':
    raise SystemExit(main())
