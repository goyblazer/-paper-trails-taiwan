#!/usr/bin/env python3
"""Refresh the embedded directory while preserving permanent IDs and curated data."""
import argparse, collections, datetime as dt, html, io, json, math, re, sys, unicodedata, urllib.parse, urllib.request, zipfile
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT=Path(__file__).resolve().parent
INDEX=ROOT/'public/index.html'
DIRECTORY_JSON=ROOT/'directory.json'
TODAY=dt.datetime.now(ZoneInfo('Asia/Taipei')).date()
MOC='https://cloud.culture.tw/frontsite/trans/SearchShowAction.do?method=doFindTypeJ&category=6'
CULTURE='https://apicp.moc.gov.tw/prec-api/opendata/dataSet/culture'
CAFE='https://cafenomad.tw/api/v1.2/cafes'
WALK='https://media.taiwan.net.tw/XMLReleaseALL_public/v2.0/Zh_tw/Attraction-json.zip'
SOURCES={'exhibitions':MOC,'stationery':CULTURE,'cafes':CAFE,'walks':WALK}
LABELS={'exhibitions':'展覽','stationery':'文具店','cafes':'咖啡廳','walks':'散步景點'}
LICENSES={'exhibitions':'https://data.gov.tw/dataset/6012','stationery':'https://data.gov.tw/dataset/177601','cafes':'https://cafenomad.tw/developers/docs/v1.2','walks':'https://data.gov.tw/dataset/7777'}
PATTERN=re.compile(r'(<script id="data" type="application/json">)(.*?)(</script>)',re.S)

def norm(s):
    return re.sub(r'[^\w\u3400-\u9fff]','',unicodedata.normalize('NFKC',str(s or '')).lower().replace('臺','台').replace('_',''))
def clean(s,limit=250):
    return re.sub(r'\s+',' ',html.unescape(re.sub(r'<[^>]*>','',str(s or '')))).strip()[:limit].replace('臺','台')
def safeurl(s):
    s=str(s or '').strip()
    return s if urllib.parse.urlparse(s).scheme in ('http','https') and urllib.parse.urlparse(s).netloc else ''
def q(s):return urllib.parse.quote(str(s),safe='')
def links(name,addr):
    s=q(name+' '+addr)
    return 'https://www.google.com/maps/search/?api=1&query='+s,'https://www.google.com/maps/dir/?api=1&destination='+s
def day(s):
    try:return dt.date.fromisoformat(str(s)[:10].replace('/','-'))
    except (ValueError,TypeError):return None
def pin(lat,lon):
    try:
        a,b=float(lat),float(lon)
        if 21.8<a<26.6 and 118<b<122.3:return a,b
    except (ValueError,TypeError):pass
    return None
def city_dist(address,cities):
    a=clean(address)
    city=next((c for c in cities if c in a),'')
    if not city:return '', ''
    tail=a.split(city,1)[1]
    tail=re.sub(r'^\s*\d{3,6}\s*','',tail).replace(city,'',1)
    district=re.match(r'^([\u3400-\u9fff]{1,5}?[區鄉鎮市])',tail)
    return city,district[1] if district else ''
def distance(a,b):
    if not a or not b:return 9999
    return math.hypot((a[0]-b[0])*111,(a[1]-b[1])*102)
def location(r):return pin(r.get('lat'),r.get('lon'))
def read_source(key,fixtures):
    if fixtures:
        f=fixtures/({'exhibitions':'exhibitions_moc.json','stationery':'culture.json','cafes':'cafenomad.json','walks':'walk_attractions.zip'}[key])
        raw=f.read_bytes()
    else:
        req=urllib.request.Request(SOURCES[key],headers={'User-Agent':'PaperTrails-Taiwan/1.0 (public directory refresh; daily/weekly)'})
        with urllib.request.urlopen(req,timeout=55) as r:
            raw=r.read(30_000_001)
        if len(raw)>30_000_000:raise ValueError('oversized response')
    if key=='walks':
        with zipfile.ZipFile(io.BytesIO(raw)) as z: return json.loads(z.read('AttractionList.json'))['Attractions']
    result=json.loads(raw)
    return result['stores'] if key=='stationery' else result

class Directory:
    def __init__(self,data):
        self.data=data;self.rows=data['rows'];self.cities=list(data['centers']);self.next=max(r['i'] for r in self.rows)+1
    def matches(self,name,city,addr,kind,sourcekey=None,point=None):
        population=[r for r in self.rows if r['kind']==kind and r['city']==city and not r.get('onlineOnly')]
        if sourcekey:
            found=[r for r in population if r.get('syncKey')==sourcekey]
            if len(found)==1:return found[0]
        namekey=norm(name); addrkey=norm(addr)
        found=[r for r in population if norm(r['name'])==namekey and (norm(r['address'])==addrkey or distance(location(r),point)<.12)]
        if len(found)==1:return found[0]
        found=[r for r in population if addrkey and norm(r['address'])==addrkey and (namekey in norm(r['name']) or norm(r['name']) in namekey)]
        return found[0] if len(found)==1 else None
    def duplicate(self,name,city,kind,point,addr):
        n=norm(name)
        for r in self.rows:
            if r['city']!=city or r['kind']!=kind:continue
            rn=norm(r['name'])
            if n==rn or (min(len(n),len(rn))>=4 and (n in rn or rn in n) and (norm(addr)==norm(r['address']) or distance(location(r),point)<.12)):return True
        return False
    def add(self,kind,name,city,district,address,key,feature,tags,source,point=None,website='',note=''):
        maps,nav=links(name,address)
        r={'i':self.next,'id':kind+'-'+str(self.next),'kind':kind,'name':name,'city':city,'district':district or '區域待確認','address':address,'tags':tags,'feature':feature,'note':note,'hours':'開放時間請查官方公告','schedule':None,'source':source,'maps':maps,'dir':nav,'webLinks':([{'type':'官方資訊','url':website}] if website else []),'webSearch':'https://www.google.com/search?q='+q(name+' '+city+' 官方資訊'),'syncKey':key,'autoAdded':True}
        self.next+=1
        if point:r.update(lat=point[0],lon=point[1],pinType=kind,pinSource='公開資料座標（請以現場為準）')
        self.rows.append(r);return r
    def checked(self,r,source):
        r['lastSourceCheck']=TODAY.isoformat();r['syncSource']=LABELS[source];r['syncSourceUrl']=LICENSES[source]
    def event_sync(self,results):
        # Culture feed is a listing, not a cancellation register. Missing events are never silently declared canceled.
        for e in results:
            name=clean(e.get('title'),180);uid=clean(e.get('UID'),100)
            start,end=day(e.get('startDate')),day(e.get('endDate'))
            if not name or not uid or not start or not end or end<TODAY or start>TODAY+dt.timedelta(days=370) or start>end:continue
            # Exclude workshops and ongoing permanent galleries from automatic expansion.
            if re.search('常設展|常態展|常態特展|長期展|休館',name) or (end-start).days>370:continue
            if re.search('課程|研習|報名|徵件|工作坊|講座|培訓|招生',name):continue
            for info in e.get('showInfo') or []:
                addr=clean(info.get('location'),200);city,district=city_dist(addr,self.cities)
                if city:addr=re.sub(r'^'+re.escape(city)+r'\s*\d{3,6}\s*'+re.escape(city),city,addr)
                if not city or not district:continue
                venue=clean(info.get('locationName'),120) or '場館'
                point=pin(info.get('latitude'),info.get('longitude'))
                key='moc:'+uid+':'+norm(addr)+':'+norm(venue)
                existing=[r for r in self.rows if r['kind']=='exhibition' and r['city']==city and (r.get('syncKey')==key or (norm(r['name'])==norm(name) and (r.get('eventStart')==start.isoformat() or norm(r.get('address'))==norm(addr))))]
                web=safeurl(e.get('sourceWebPromote')) or safeurl(e.get('webSales')) or 'https://www.google.com/search?q='+q(name+' '+venue+' 展覽')
                if existing:
                    r=existing[0]
                    # Direct organiser information remains authoritative; source feed can update its own events.
                    if not r.get('autoAdded') and r['source']!=LICENSES['exhibitions']:continue
                else:
                    # Avoid duplicate title at the same venue where the original date was edited.
                    r=self.add('exhibition',name,city,district,addr,key,'展覽活動',['展覽'],LICENSES['exhibitions'],point,web,'文化部公開藝文活動資料，出發前請查主辦方公告。')
                r.update(eventStart=start.isoformat(),eventEnd=end.isoformat(),eventPrice=clean(info.get('price'),150),venue=venue,syncKey=key)
                if r.get('autoAdded'):
                    r.update(hours='展期／開放時段以主辦方公告為準',webLinks=[{'type':'展覽資訊（主辦方／搜尋）','url':web}],maps=links(venue,addr)[0],dir=links(venue,addr)[1])
                    if point:r.update(lat=point[0],lon=point[1],pinSource='文化部藝文活動場館座標',pinType='venue')
                self.checked(r,'exhibitions')
    def stationery_sync(self,results):
        for e in results:
            name=clean(e.get('storeName'),150);addr=clean(e.get('storeAddress'),200)
            city=clean(e.get('city'));district=clean(e.get('area'))
            if not name or not addr or city not in self.cities or not district:continue
            point=pin(e.get('latitude'),e.get('longitude'))
            # Only locations with creative/craft retail classification and stationery-related names.
            short=re.sub(r'[（(].*','',name).strip()
            related=bool(re.search('文具|文房具|鋼筆|手帳|紙膠帶|印章|紙品|紙本',short))
            matched=self.matches(short,city,addr,'stationery',point=point)
            if not matched:
                aliases={'小徑文房具/小徑門市':'小徑文化','文明鋼筆股份有限公司':'SKB 文明鋼筆'}
                if short in aliases:matched=next((r for r in self.rows if r['name']==aliases[short] and r['city']==city),None)
            if matched and not matched.get('onlineOnly'):
                if not location(matched) and point and norm(matched['address'])==norm(addr):
                    matched.update(lat=point[0],lon=point[1],pinSource='文化部文化幣 POI（名稱地址吻合）',pinType='address')
                self.checked(matched,'stationery');continue
            cat=e.get('category','');sub=e.get('subCategory','')
            if not related or not cat.startswith('7.') or not ('實體營業門市' in sub or '文創園區' in sub):continue
            if re.search('101文具|503文具|金玉堂|墊腳石|享亮|批發|雄獅|誠品',short):continue
            if self.duplicate(short,city,'stationery',point,addr):continue
            tag='鋼筆墨水' if '鋼筆' in short else '手帳拼貼' if re.search('手帳|紙膠帶',short) else '印章紙品' if re.search('印章|紙品',short) else '文具選物'
            r=self.add('stationery',short,city,district,addr,'culture:'+norm(short)+':'+norm(addr),'藝文文具店・公開名錄',[tag,'文具店'],LICENSES['stationery'],point,note='文化部藝文消費點新增名錄；獨立經營及現場營業狀態請查店家公告。')
            if point:r.update(pinSource='文化部文化幣 POI',pinType='address')
            self.checked(r,'stationery')
    def cafe_sync(self,results):
        for e in results:
            name=clean(e.get('name'),140);addr=clean(e.get('address'),200)
            city,district=city_dist(addr,self.cities);point=pin(e.get('latitude'),e.get('longitude'));uid=clean(e.get('id'),100)
            if not name or not city or not district or not uid:continue
            key='nomad:'+uid;url=safeurl(e.get('url'));hours=clean(e.get('open_time'),200)
            # Never guess a moved business or tag a retro-styled location as an old house.
            matched=self.matches(name,city,addr,'cafe',key,point)
            if not matched:matched=self.matches(name,city,addr,'stationery',key,point)
            if matched and (matched['kind']=='cafe' or '咖啡廳' in matched['tags']):
                matched['syncKey']=key
                if not location(matched) and point and norm(matched['address'])==norm(addr):matched.update(lat=point[0],lon=point[1],pinSource='Cafe Nomad（地址相符）',pinType='cafe')
                if url and not matched.get('webLinks'):matched['webLinks']=[{'type':'店家網站／社群','url':url}]
                if hours:matched['communityHours']=hours
                self.checked(matched,'cafes');continue
            # Curated expansion: only explicitly named roasting/specialty cafés, close to existing stationery locations.
            if not point or not url or not re.search('自家烘焙|自烘|精品咖啡|手沖|roaster|roasting|specialty coffee',name,re.I):continue
            if re.search('星巴克|路易莎|cama|85度|伯朗|全家|7-eleven|連鎖|丹堤|成真咖啡',name,re.I):continue
            if not any(r['kind']=='stationery' and r['city']==city and distance(location(r),point)<1.0 for r in self.rows):continue
            if self.duplicate(name,city,'cafe',point,addr) or self.duplicate(name,city,'stationery',point,addr):continue
            r=self.add('cafe',name,city,district,addr,key,'自烘／精品咖啡（名稱標示）',['咖啡廳','特色咖啡店'],LICENSES['cafes'],point,url,'Cafe Nomad 公開資料推薦候選；是否營業請查店家公告。')
            r.update(cafeCategory='特色咖啡店',pinSource='Cafe Nomad 社群座標',pinType='cafe')
            if hours:r.update(hours=hours+'（社群回報，請確認）',communityHours=hours)
            self.checked(r,'cafes')
    def walk_sync(self,results):
        for e in results:
            uid=clean(e.get('AttractionID'),100).lower();name=clean(e.get('AttractionName'),150)
            if not uid or not name:continue
            source='https://media.taiwan.net.tw/zh-tw/portal/travel/details/'+uid
            key='tourism:'+uid
            matched=next((r for r in self.rows if r['kind']=='walk' and (r.get('syncKey')==key or r['source'].lower()==source.lower())),None)
            status=e.get('ServiceStatus')
            if matched:
                # Explicit non-open status, not absence. Keep the record and user collections.
                matched['closureNotice']='官方資料標示非正常開放，出發前請確認' if status!=1 or e.get('IsPublicAccess')==0 else ''
                self.checked(matched,'walks')
                if matched['closureNotice']:matched['schedule']=None;matched['hours']=matched['closureNotice']
            if status!=1 or e.get('IsPublicAccess')==0:continue
            p=e.get('PostalAddress') or {};city=clean(p.get('City'));district=clean(p.get('Town'));point=pin(e.get('PositionLat'),e.get('PositionLon'))
            if city not in self.cities or not district or not point:continue
            addr=city+district+clean(p.get('StreetAddress') or '（請由地圖定位）')
            url=safeurl(e.get('WebsiteURL'))
            # Narrow categories to suitable culture-oriented walks; do not import all 6,000 attractions.
            if not matched:
                if not re.search('文創園區|文化園區|藝術村|藝術園區|老街|美術館|眷村文化|文學館|鐵道文化|河濱公園|海濱公園',name):continue
                if self.duplicate(name,city,'walk',point,addr):continue
                feat='老街・歷史建築' if '老街' in name else '河岸・海景散步' if re.search('河濱|海濱',name) else '文創・藝文空間'
                matched=self.add('walk',name,city,district,addr,key,feat,['散步景點',feat],source,point,url or source,'交通部觀光署景點資料，適合安排在地散步；請確認開放公告。')
            matched.update(syncKey=key,lat=point[0],lon=point[1],pinSource='交通部觀光署公開景點座標')
            if matched.get('autoAdded'):
                matched.update(address=addr,district=district,maps=links(name,addr)[0],dir=links(name,addr)[1])
            hours=clean(e.get('ServiceTimeInfo'),200)
            if hours:matched.update(hours=hours+'（官方公開資料）',schedule=None)
            elif matched.get('closureNotice')=='':matched.update(hours='官方景點資訊：開放時間請查公告')
            if url and not any(x.get('url')==url for x in matched.get('webLinks',[])):matched.setdefault('webLinks',[]).insert(0,{'type':'景點網站','url':url})
            self.checked(matched,'walks')
    def refresh(self,key,results):
        if not isinstance(results,list) or len(results)<{'exhibitions':10,'stationery':100,'cafes':100,'walks':100}[key]:raise ValueError('unexpectedly small feed; previous data retained')
        getattr(self,{'exhibitions':'event_sync','stationery':'stationery_sync','cafes':'cafe_sync','walks':'walk_sync'}[key])(results)

def render(initial,data):
    rows=data['rows'];status=data.get('refreshStatus',{});active=[r for r in rows if not r.get('eventEnd') or r['eventEnd']>=TODAY.isoformat()]
    n=len(active);pins=sum(bool(r.get('lat')) for r in active);stat=sum(r['kind']=='stationery' for r in active);statpin=sum(r['kind']=='stationery' and bool(r.get('lat')) for r in active)
    summary='　'.join(LABELS[k]+'：'+str(status.get(k,{}).get('success') or '尚未同步')+('（本次未成功，保留上次資料）' if status.get(k,{}).get('failed') else '') for k in SOURCES)
    h=lambda v:html.escape(str(v),quote=True)
    t=PATTERN.sub(lambda m:m[1]+json.dumps(data,ensure_ascii=False,separators=(',',':')).replace('<','\\u003c')+m[3],initial,count=1)
    t=re.sub(r'<div class="cover-count">.*?</div>',lambda m:f'<div class="cover-count">全台 22 縣市 · 文具、咖啡、展覽、景點 · {n} 個地點</div>',t,count=1,flags=re.S)
    t=re.sub(r'<b>\d+</b><span>文具地點</span>',f'<b>{stat}</b><span>文具地點</span>',t,count=1)
    t=re.sub(r'<b>\d+</b><span>門牌定位</span>',f'<b>{statpin}</b><span>門牌定位</span>',t,count=1)
    t=re.sub(r'(<strong id="resultCount">).*?(</strong>)',lambda m:m[1]+f'{n} 個地點'+m[2],t,count=1)
    t=re.sub(r'(<b id="pinSummary">).*?(</b>)',lambda m:m[1]+f'{pins} 個地點已定位'+m[2],t,count=1)
    footer=f'全台名錄 {n} 個目前可瀏覽地點｜{summary}。展覽過期自動隱藏。店家及景點臨時異動請查官方公告。'
    t=re.sub(r'<p class="footerline">.*?</p>',lambda m:'<p class="footerline">'+h(footer)+'</p>',t,count=1,flags=re.S)
    for city in data['centers']:
        count=sum(r['city']==city for r in active)
        t=re.sub(r'(<option value="'+re.escape(city)+r'">'+re.escape(city)+r' \()\d+(\)</option>)',lambda m:m[1]+str(count)+m[2],t,count=1)
    fallback='<section class="fallback"><h1>壹柒逛文具・全台散步地圖</h1><p>'+h(footer)+'</p>'
    for city in data['centers']:
        rs=[r for r in active if r['city']==city]
        fallback+='<details><summary>'+h(city)+'（'+str(len(rs))+'）</summary><ul>'+''.join('<li><a href="'+h(r['maps'])+'" target="_blank" rel="noopener">'+h(r['name'])+'</a>　'+h(r['address'])+('｜展期 '+h(r.get('eventStart'))+' 至 '+h(r.get('eventEnd')) if r.get('eventEnd') else '')+'</li>' for r in rs)+'</ul></details>'
    t=re.sub(r'<section class="fallback">.*?</section>',lambda m:fallback+'</section>',t,count=1,flags=re.S)
    # Source drawer: replace only plain text, escape JS-sensitive characters.
    details=f'壹柒逛文具・全台文具散步地圖。現在 {n} 個有效地點，{pins} 個已定位。自動來源上次成功：{summary}。日期是來源同步日，不代表每家店實地查證。舊店家未出現在公開資料不等於歇業；評價仍以 Google Maps 最新資訊為準。'
    t=re.sub(r'(<h2>圖資與名錄</h2><p>).*?(</p>)',lambda m:m[1]+h(details)+m[2],t,count=1)
    t=t.replace('政府資料開放授權條款第1版；本版 2026/12/30 資料','政府資料開放授權條款第1版')
    if "if(r.closureNotice)return" not in t:
        t=t.replace("function opening(r){","function opening(r){if(r.closureNotice)return {open:false,label:r.closureNotice,known:false};",1)
        t=t.replace("escape(r.hours)+week","escape(r.hours)+(r.communityHours?'<p>社群回報營業時間：'+escape(r.communityHours)+'（請以店家公告為準）</p>':'')+week",1)
        t=t.replace("escape(r.note)+'</p><div class=\"det-actions\">","escape(r.note)+'</p>'+(r.lastSourceCheck?'<p class=\"muted\">資料來源同步：'+escape(r.lastSourceCheck)+'（非實地查核） <a href=\"'+escape(r.syncSourceUrl)+'\" target=\"_blank\" rel=\"noopener noreferrer\">來源 ↗</a></p>':'')+'<div class=\"det-actions\">",1)
    return t

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--data-only',action='store_true');ap.add_argument('--fixtures',type=Path);ap.add_argument('--all',action='store_true');ap.add_argument('--index',type=Path,default=INDEX);ap.add_argument('--date',type=dt.date.fromisoformat)
    args=ap.parse_args()
    global TODAY
    if args.date:TODAY=args.date
    data=json.loads(DIRECTORY_JSON.read_text())
    args.data_only=True
    status=data.setdefault('refreshStatus',{})
    keys=list(SOURCES) if args.all or TODAY.weekday()==0 else ['exhibitions']
    for key in keys:
        try:
            payload=read_source(key,args.fixtures)
            # Apply atomically per source, so partial failures cannot corrupt the directory.
            import copy
            candidate=copy.deepcopy(data);d=Directory(candidate);d.refresh(key,payload)
            candidate.setdefault('refreshStatus',{})[key]={'success':TODAY.isoformat(),'failed':False}
            data=candidate;status=data['refreshStatus'];print(key,'OK',len(d.rows))
        except Exception as exc:
            print(key,'FAILED',repr(exc),file=sys.stderr)
            status=data.setdefault('refreshStatus',{});status.setdefault(key,{})['failed']=True
    ids=[r['i'] for r in data['rows']]
    assert len(set(ids))==len(ids)
    assert len(data['rows'])>=414
    if args.data_only:
        # No geometry needed in daily update: immutable geodata stays with the HTML.
        tmp=DIRECTORY_JSON.with_suffix('.tmp');tmp.write_text(json.dumps({'rows':data['rows'],'refreshStatus':data['refreshStatus'],'centers':data['centers']},ensure_ascii=False,separators=(',',':'))+'\n');tmp.replace(DIRECTORY_JSON)
    else:
        output=render(original,data)
        tmp=args.index.with_suffix('.tmp');tmp.write_text(output);tmp.replace(args.index)
if __name__=='__main__':main()
