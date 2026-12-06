import asyncio, random, re, subprocess, html
from pathlib import Path
import requests
from PIL import Image, ImageDraw, ImageFont, ImageEnhance
import edge_tts
from content import TOPICS

OUT=Path("output"); OUT.mkdir(exist_ok=True)
W,H=1080,1920
VOICE="hi-IN-MadhurNeural"; RATE="-3%"; PITCH="+0Hz"
GOLD=(244,194,92); WHITE=(250,250,246); BG=(10,18,38)
FONT="/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"

def run(cmd): subprocess.run(cmd,check=True)
def font(n): return ImageFont.truetype(FONT,n) if Path(FONT).exists() else ImageFont.load_default()
def sentences(t): return [x.strip() for x in re.split(r"(?<=[.!?।])\s+",t.strip()) if x.strip()]

def topic_image(topic):
    query=topic.get("image_query",topic["title"])
    try:
        p=requests.get("https://commons.wikimedia.org/w/api.php",params={
            "action":"query","generator":"search","gsrsearch":query,"gsrnamespace":6,
            "gsrlimit":6,"prop":"imageinfo","iiprop":"url|extmetadata","iiurlwidth":1500,
            "format":"json"},headers={"User-Agent":"MindUnlockedEducationalReels/1.0"},timeout=20)
        p.raise_for_status()
        pages=p.json().get("query",{}).get("pages",{})
        for page in pages.values():
            info=page.get("imageinfo",[{}])[0]; url=info.get("thumburl") or info.get("url")
            if not url: continue
            data=requests.get(url,timeout=20); data.raise_for_status()
            src=OUT/"source.jpg"; src.write_bytes(data.content)
            im=Image.open(src).convert("RGB")
            scale=max(W/im.width,H/im.height); im=im.resize((int(im.width*scale),int(im.height*scale)))
            x=(im.width-W)//2; y=(im.height-H)//2; im=im.crop((x,y,x+W,y+H))
            im=ImageEnhance.Brightness(im).enhance(.42); im.save(OUT/"background.jpg")
            meta=info.get("extmetadata",{})
            artist=re.sub("<.*?>","",meta.get("Artist",{}).get("value","Author not listed"))
            lic=html.unescape(meta.get("LicenseShortName",{}).get("value","Wikimedia Commons"))
            return im, f"Image credit: {artist}; {lic}; https://commons.wikimedia.org/wiki/{page.get('title','')}"
    except Exception as e: print("Using designed background:",e)
    im=Image.new("RGB",(W,H),BG); d=ImageDraw.Draw(im)
    d.ellipse((500,200,1300,1000),outline=(34,55,90),width=20)
    d.ellipse((-300,1000,500,1800),outline=(34,55,90),width=20)
    return im,"Background artwork: generated locally"

def wrap(draw,text,f,maxw):
    lines=[]; cur=""
    for word in text.upper().split():
        test=word if not cur else cur+" "+word
        if draw.textbbox((0,0),test,font=f)[2] <= maxw: cur=test
        else:
            if cur: lines.append(cur)
            cur=word
    if cur: lines.append(cur)
    return lines

def scene(bg,sentence,i,total):
    im=bg.copy(); d=ImageDraw.Draw(im)
    shade=Image.new("RGBA",(W,H),(5,12,27,85)); im=Image.alpha_composite(im.convert("RGBA"),shade).convert("RGB")
    d=ImageDraw.Draw(im)
    d.rounded_rectangle((48,100,1032,1815),radius=48,outline=GOLD,width=4)
    d.text((95,175),"MIND UNLOCKED",font=font(48),fill=GOLD)
    d.text((98,250),"PSYCHOLOGY  •  MIND FACTS",font=font(25),fill=(160,178,205))
    size=72
    while size>=40:
        f=font(size); lines=wrap(d,sentence,f,880)
        boxes=[d.textbbox((0,0),x,font=f) for x in lines]
        heights=[b[3]-b[1] for b in boxes]; gap=int(size*.38)
        total_h=sum(heights)+gap*(len(lines)-1)
        if total_h<=900 and max(b[2]-b[0] for b in boxes)<=880: break
        size-=2
    y=(H-total_h)//2
    for line,b,h in zip(lines,boxes,heights):
        width=b[2]-b[0]; x=max(100,min((W-width)//2,W-100-width))
        d.text((x+3,y+4),line,font=f,fill=(0,0,0)); d.text((x,y),line,font=f,fill=WHITE)
        y+=h+gap
    d.rounded_rectangle((100,1610,980,1700),radius=28,fill=(13,28,51))
    d.text((140,1634),f"FACT {i:02d} / {total:02d}",font=font(30),fill=GOLD)
    p=OUT/f"scene_{i:02d}.png"; im.save(p); return p

async def make_audio(sentence,path):
    tts=edge_tts.Communicate(sentence,VOICE,rate=RATE,pitch=PITCH)
    words=[]
    with path.open("wb") as f:
        async for part in tts.stream():
            if part["type"]=="audio": f.write(part["data"])
            elif part["type"]=="WordBoundary":
                words.append((part.get("text",""),part.get("offset",0)/10_000_000,part.get("duration",0)/10_000_000))
    return words

def ass_time(t):
    cs=max(0,round(t*100)); h,cs=divmod(cs,360000); m,cs=divmod(cs,6000); s,c=divmod(cs,100)
    return f"{h}:{m:02d}:{s:02d}.{c:02d}"

def build(topic):
    ss=sentences(topic["narration"]); bg,credit=topic_image(topic)
    timeline=0; audio=[]; clips=[]; rows=[]
    for i,s in enumerate(ss,1):
        mp3=OUT/f"voice_{i:02d}.mp3"; wav=OUT/f"voice_{i:02d}.wav"
        words=asyncio.run(make_audio(s,mp3))
        run(["ffmpeg","-y","-i",str(mp3),"-ar","48000","-ac","2",str(wav)])
        dur=float(subprocess.check_output(["ffprobe","-v","error","-show_entries","format=duration","-of","default=nw=1:nk=1",str(wav)],text=True).strip())
        audio.append(wav); pic=scene(bg,s,i,len(ss)); clip=OUT/f"clip_{i:02d}.mp4"
        run(["ffmpeg","-y","-loop","1","-i",str(pic),"-t",f"{dur:.3f}","-vf","zoompan=z='min(zoom+0.0005,1.07)':d=1:s=1080x1920:fps=30,format=yuv420p","-r","30","-an","-c:v","libx264","-preset","veryfast","-pix_fmt","yuv420p",str(clip)])
        clips.append(clip); rows.append((s,words,timeline,timeline+dur)); timeline+=dur
    al=OUT/"audio.txt"; al.write_text("".join(f"file '{p.resolve()}'\n" for p in audio))
    joined=OUT/"voice.wav"; run(["ffmpeg","-y","-f","concat","-safe","0","-i",str(al),"-c","copy",str(joined)])
    vl=OUT/"video.txt"; vl.write_text("".join(f"file '{p.resolve()}'\n" for p in clips))
    silent=OUT/"silent.mp4"; run(["ffmpeg","-y","-f","concat","-safe","0","-i",str(vl),"-c","copy",str(silent)])
    ass=["""[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
[V4+ Styles]
Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding
Style: Word,DejaVu Sans,54,&H005CC2F4,&H00F6FAFA,&H00101826,&H990A1226,1,0,1,3,1,2,90,90,260,1
[Events]
Format: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text
"""]
    for s,words,start,end in rows:
        if words:
            karaoke="".join(r"{\k"+str(max(1,round(d*100)))+"}"+w.replace("{",r"\{").replace("}",r"\}")+" " for w,off,d in words).strip()
        else: karaoke=s
        ass.append(f"Dialogue: 0,{ass_time(start)},{ass_time(end)},Word,,0,0,0,,{karaoke}\n")
    assfile=OUT/"captions.ass"; assfile.write_text("".join(ass),encoding="utf-8")
    final=OUT/"reel.mp4"
    run(["ffmpeg","-y","-i",str(silent),"-i",str(joined),"-vf",f"subtitles={assfile.name}","-map","0:v:0","-map","1:a:0","-c:v","libx264","-preset","veryfast","-crf","20","-c:a","aac","-b:a","192k","-af","loudnorm=I=-16:TP=-1.5:LRA=11","-shortest","-movflags","+faststart",str(final)])
    (OUT/"caption.txt").write_text(topic["narration"]+"\n\n"+topic["caption"]+"\nSource: "+topic["source"]+"\n"+credit,encoding="utf-8")
    print("Created",final,"with topic image, word-timed gold karaoke captions and normalized voice.")
    print("Male Hindi voice:",VOICE,"rate:",RATE)

if __name__=="__main__":
    topic=random.choice(TOPICS); print("Creating:",topic["title"]); build(topic)
            
