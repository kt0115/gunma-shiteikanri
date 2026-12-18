import json, re, time, io, unicodedata, urllib.request, urllib.robotparser
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.parse import urljoin,urlsplit
from bs4 import BeautifulSoup
ROOT=Path(__file__).parent
OUT=ROOT/'docs'/'feed.json'
AGENT='GunmaPublicNoticeMonitor/1.0'
def date_in(text):
    for m in re.finditer(r'(令和\s*(元|\d+)年|(20\d{2})年)\s*(\d{1,2})月\s*(\d{1,2})日',text):
        try:
            year=int(m[3]) if m[3] else 2018+(1 if m[2]=='元' else int(m[2]))
            return datetime(year,int(m[4]),int(m[5])).date().isoformat()
        except ValueError: pass
    return None

def pdf_text(raw):
    from pypdf import PdfReader
    reader=PdfReader(io.BytesIO(raw))
    return ' '.join((p.extract_text() or '') for p in reader.pages[:40])

def read_document(url, robots):
    if not robots.can_fetch(AGENT,url): raise ValueError('robots.txt')
    with urllib.request.urlopen(urllib.request.Request(url,headers={'User-Agent':AGENT}),timeout=20) as r:
        raw=r.read(10000001)
        if len(raw)>10000000: raise ValueError('document too large')
        if raw.startswith(b'%PDF-') or 'application/pdf' in r.headers.get('Content-Type',''):
            return pdf_text(raw),None
        doc=BeautifulSoup(raw,'html.parser')
        return doc.get_text(' ',strip=True),doc

def enrich(item):
    title=item['title']
    if re.search('選定結果|選定経過|候補者の決定',title):
        item['status']='選定結果'
        return
    try:
        url=item['url']
        if not url.startswith('https://'): return
        p=urlsplit(url)
        robots=urllib.robotparser.RobotFileParser(p.scheme+'://'+p.netloc+'/robots.txt'); robots.read()
        if not robots.can_fetch(AGENT,url): return
        text,doc=read_document(url,robots)
        evidence_url=url
        if doc is not None and not re.search(r'(応募|申請)(期間|期限|締切)',text):
            for a in doc.select('a[href]'):
                link=urljoin(url,a['href']).split('#')[0]
                if urlsplit(link).netloc!=p.netloc or not link.startswith('https://') or not urlsplit(link).path.lower().endswith('.pdf'): continue
                if not re.search('募集要項|公募要項|募集案内',a.get_text(' ',strip=True)): continue
                try:
                    time.sleep(2)
                    pdf,_=read_document(link,robots)
                    if pdf.strip():
                        text=pdf
                        evidence_url=link
                        break
                except Exception: continue
        text=unicodedata.normalize('NFKC',text)
        for key in ['deadline','end','forecast','evidence','evidence_url','status','detail_error']:
            item.pop(key,None)
        for m in re.finditer(r'(?:応募|申請|申込|提出|受付)(?:書類|書|期間|期限|締切|締め切り|受付|の提出|の受付){1,4}[：:　 ]*([^。]{0,160})',text):
            dates=list(re.finditer(r'(令和\s*(?:元|\d+)年|20\d{2}年)\s*\d{1,2}月\s*\d{1,2}日',m[1]))
            if not dates: continue
            if len(dates)>1 and not re.search('から|～|〜|まで',m[1]): continue
            deadline=date_in(dates[-1][0])
            if deadline:
                item['deadline']=deadline
                item['evidence']='自動抽出・要原文確認：'+m[0][:180]
                item['evidence_url']=evidence_url
                break
        if re.search('募集を終了しました|募集は終了しました',text): item['status']='募集終了'
        for m in re.finditer(r'指定(?:管理)?期間[：:　 ]*([^。]{0,150})',text):
            dates=list(re.finditer(r'(令和\s*(?:元|\d+)年|20\d{2}年)\s*\d{1,2}月\s*\d{1,2}日',m[1]))
            if len(dates)==2 and re.search('から|～|〜|まで',m[1]):
                end=date_in(dates[-1][0])
                if end:
                    item['end']=end
                    d=datetime.fromisoformat(end)-timedelta(days=180)
                    item['forecast']=d.strftime('%Y-%m')+'頃（満了180日前の目安）'
                    break
    except Exception as e:
        item['detail_error']=str(e)
    finally: time.sleep(2)

def collect():
    old=json.loads(OUT.read_text()) if OUT.exists() else {'items':[]}
    items={x['url']:x for x in old['items']}; reports=[]
    now=datetime.now(timezone(timedelta(hours=9))).isoformat()
    for s in json.loads((ROOT/'sources.json').read_text()):
        url=s['url']; origin='{0.scheme}://{0.netloc}'.format(urlsplit(url))
        try:
            robots=urllib.robotparser.RobotFileParser(origin+'/robots.txt'); robots.read()
            if not robots.can_fetch(AGENT,url): raise RuntimeError('robots.txt により収集不可')
            with urllib.request.urlopen(urllib.request.Request(url,headers={'User-Agent':AGENT}),timeout=25) as r:
                soup=BeautifulSoup(r.read(),'html.parser')
            n=0
            pages=[(url,soup)]
            if s.get('discovery'):
                candidates=[]
                for a in soup.select('a[href]'):
                    label=' '.join(a.stripped_strings)
                    target=urljoin(url,a['href']).split('#')[0]
                    if urlsplit(target).netloc!=urlsplit(url).netloc or target==url or urlsplit(target).scheme!='https': continue
                    if re.search('指定管理|入札|公募|募集情報|事業者向け|行政情報|新着情報',label) and not target.lower().endswith('.pdf'):
                        if target not in candidates: candidates.append(target)
                for target in candidates[:6]:
                    if not robots.can_fetch(AGENT,target): continue
                    try:
                        time.sleep(2)
                        with urllib.request.urlopen(urllib.request.Request(target,headers={'User-Agent':AGENT}),timeout=15) as r:
                            pages.append((target,BeautifulSoup(r.read(2000000),'html.parser')))
                    except Exception as e:
                        reports.append({'town':s['town'],'url':target,'ok':False,'error':str(e)})
            seen=set()
            for page,doc in pages:
                for a in doc.select('a[href]'):
                    title=' '.join(a.stripped_strings); target=urljoin(page,a['href']).split('#')[0]
                    if urlsplit(target).netloc!=urlsplit(url).netloc or target==page or target in seen: continue
                    if not re.search('指定管理',title) or not re.search('募集|公募|選定|指定期間',title): continue
                    if len(title)<8: continue
                    seen.add(target)
                    previous=items.get(target,{})
                    items[target]={**previous,'town':s['town'],'title':title,'url':target,'first_seen':previous.get('first_seen',now),'last_seen':now}
                    enrich(items[target])
                    n+=1
            reports.append({'town':s['town'],'url':url,'ok':True,'count':n,'pages_checked':len(pages),'discovery':bool(s.get('discovery'))})
        except Exception as e: reports.append({'town':s['town'],'url':url,'ok':False,'error':str(e)})
        time.sleep(2)
    OUT.write_text(json.dumps({'updated':now,'new_items':[x for x in items.values() if x.get('first_seen')==now],'sources':reports,'items':sorted(items.values(),key=lambda x:x['first_seen'],reverse=True)},ensure_ascii=False,indent=2))
if __name__=='__main__': collect()
