"""Build the two handbooks from the adjacent Markdown files. Python 3.12 + PyMuPDF."""
from pathlib import Path

import pymupdf as pdf

ROOT = Path(__file__).resolve().parent
ink = (0.08,0.18,0.22)
muted = (0.24,0.35,0.39)
white = (1,1,1)
paper = (0.931,0.955,0.955)
font = {key: pdf.Font(key) for key in ("helv","hebo","cour")}


def write(page, x, y, text, size=11, color=ink, face="helv", width=509):
    lines = []
    line = ""
    for word in text.replace("’","'").replace("–","-").split():
        trial = (line + " " + word).strip()
        if font[face].text_length(trial,fontsize=size) > width:
            if not line:
                raise ValueError(word)
            lines.append(line)
            line = word
        else:
            line = trial
    for line in lines + [line]:
        page.insert_text((x,y),line,fontname=face,fontsize=size,color=color)
        y += size*1.35
    return y


def box(p,x,y,w,h,c):
    p.draw_rect((x,y,x+w,y+h),color=None,fill=c)


def render(source,filename,accent):
    content=(ROOT/source).read_text()
    title,*pages=content.strip().split("\n## ")
    title=title.strip("# ")
    doc=pdf.open()
    toc=[]
    for idx,raw in enumerate(pages,1):
        lines=[l.strip() for l in raw.strip().splitlines() if l.strip()]
        name,deck,*body=lines
        toc.append([1,name,idx])
        p=doc.new_page(width=595,height=842)
        box(p,0,0,595,6,accent)
        write(p,42,39,"AROMA    /    "+title.upper(),10,accent,"hebo")
        write(p,449,39,"15 DECEMBER 2026",9,muted,"hebo")
        if idx==1:
            box(p,42,60,511,142,ink)
            write(p,58,105,name,26,white,"hebo",475)
            y=write(p,58,136,deck,12,white,width=470)
            assert y<207
            start=234
        else:
            y=write(p,42,87,name,23,ink,"hebo")
            y=write(p,42,y+1,deck,11.7,muted)
            start=y+16
        pos=start
        groups=sum(l.startswith("### ") for l in body)
        def draw(gap,execute):
            y=pos
            for line in body:
                if line.startswith("### "):
                    y+=gap
                    if execute:box(p,42,y-11,4,14,accent)
                    y=write(p,54,y,line[4:],13.5,accent,"hebo",498)+3
                elif line.startswith("> "):
                    y+=7
                    if execute:box(p,42,y-14,511,29,paper)
                    y=write(p,52,y+3,line[2:],10,ink,"cour",490)+15
                elif line.startswith("File "):
                    y=write(p,42,y+1,line,9.3,muted,"hebo")+4
                else:
                    y=write(p,42,y,line,11.3,ink)+5
            return y
        # Measure once in a scratch page for consistent section spacing.
        orig=p
        tmp=pdf.open()
        p=tmp.new_page(width=595,height=1200)
        height=draw(0,False)
        tmp.close()
        p=orig
        gap=max(6,min(32,(764-height)/max(groups,1)))
        end=draw(gap,True)
        if end>789: raise ValueError((name,end))
        box(p,42,787,511,1,paper)
        write(p,42,810,"Aroma   /   "+title,9,muted)
        write(p,509,810,f"{idx:02} / {len(pages):02}",9,accent,"hebo")
    doc.set_toc(toc)
    doc.set_metadata({"title":"Aroma | "+title,"author":"Aroma project documentation"})
    dest=ROOT.parent/filename
    doc.save(dest,deflate=True,garbage=4)
    check=pdf.open(dest)
    for page in check:
        assert all(w[0]>0 and w[2]<560 and w[3]<825 for w in page.get_text("words"))
    print(filename,len(check),"pages",sum(len(p.get_text("words")) for p in check),"words")


if __name__=="__main__":
    render("repairs.md","Aroma-Corrections.pdf",(0.60,0.235,0.122))
    render("guide.md","Aroma-Project-Guide.pdf",(0,0.375,0.35))
    render("verification.md","Aroma-Verification.pdf",(0.14,0.27,0.51))
