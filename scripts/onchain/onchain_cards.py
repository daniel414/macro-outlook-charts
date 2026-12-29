#!/usr/bin/env python3
"""/btccheckonchain 的 8 張橫式卡片。由 onchain_six.produce() 呼叫，不單獨發布。
版型、結論句規則（RULES、conclusions）取自已核准的預覽腳本 preview_onchain_carousel.py，措辭不要改。
只用資料日 A["today"]（含）以前的資料；任何一張做不出來就丟例外，由呼叫端退回舊圖文。"""
import math,re,sys
from pathlib import Path
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
import matplotlib.ticker as tk
from matplotlib import font_manager as fm
from matplotlib.collections import LineCollection
from matplotlib.lines import Line2D
from matplotlib.patches import Rectangle
from matplotlib.text import Text
import onchain_six as O
from onchain_selfchart import load_site_json

BG="#050505";FG="#f5f5f5";MUTED="#b8b8b8"
GREEN="#4ade80";RED="#f87171"
W,H=12.,9.
JARGON=O.JARGON
CARD_IDS=["risk","cost","distance","loss","sth","psip","aviv","mvrv"]
# 取自網站 compositeRisk.ts 的 COMPOSITE_ZONES；分段規則為 value <= max。只用在風險卡上色，文字分類仍用 onchain_six.RISK_Z。
ZONES=[(0.1,"#1E3A8A"),(0.2,"#1D4ED8"),(0.3,"#0891B2"),(0.4,"#0D9488"),(0.5,"#16A34A"),
       (0.6,"#CA8A04"),(0.7,"#EA580C"),(0.8,"#F97316"),(0.9,"#EF4444"),(1.01,"#DC2626")]
def risk_color(v):
    x=float(v)
    if not math.isfinite(x) or x<0 or x>1:return "#FFFFFF"
    return next(c for m,c in ZONES if x<=m)
def series(stem):
    """網站資料檔轉成時間序列；load_site_json 只讀不寫快取。"""
    pts=load_site_json(stem)[0]["points"]
    return pd.Series({pd.Timestamp(p["time"]):p["value"] for p in pts if p.get("value") is not None},dtype=float).sort_index()
def num(t):return float(mdates.date2num(pd.Timestamp(t).to_pydatetime()))
def money(x):return "$"+format(x,",.0f")
def cap(x):
    if abs(x)>=1e12:return "$"+format(x/1e12,".2f")+"T"
    if abs(x)>=1e9:return "$"+format(x/1e9,".1f")+"B"
    return "$"+format(x/1e6,".1f")+"M"

RULES={
"risk":"風險 <0.2 低風險、<0.4 偏低、<0.6 中性、<0.8 偏高、≥0.8 高風險；較 7 日前變化 ±0.01",
"cost":"當日收盤與短期持有者成本比較，並看 7 日前是否同向",
"distance":"當日收盤逐一比較四項成本，高於、低於、相等分別計數",
"loss":"7 日平均每日實現虧損 ≥ 過去 1,460 日第 95 百分位為大量認賠；較 7 日前變化 ±5%",
"sth":"振盪值 ≤−1 超賣、≥1 過熱，其餘介於兩者；較 7 日前變化 ±0.1",
"psip":"獲利供給 <50% 不到一半、50%–<60% 略超過一半、60%–<80% 多數、≥80% 絕大多數；較 7 日前變化 ±1 個百分點",
"aviv":"依當日 AVIV 標準差區間：低於 −2σ 極度便宜、−1.5σ 很便宜、−1σ 便宜、<+1σ 中性、<+1.5σ 偏貴、<+2σ 很貴、其餘過熱；較 7 日前變化 ±2%",
"mvrv":"MVRV Z <0 低於零、=0 等於零、>0 高於零；較 7 日前變化 ±0.05"
}

def trend(a,b,tol,up,down,flat):
    d=a-b
    return up if d>tol+1e-12 else down if d< -tol-1e-12 else flat

def conclusions(x):
    out={}
    r,r0=x["RISK"],x["RISK_7"]
    zone=O.risk_zone(r)[1]
    rt=trend(r,r0,.01,"風險比一週前上升","風險比一週前下降","與一週前相近")
    phrases={"低風險":"BTC 處於低風險區","偏低":"BTC 風險偏低","中性":"BTC 風險處於中性區","偏高":"BTC 風險偏高","高風險":"BTC 處於高風險區"}
    out["risk"]=phrases[zone]+"，"+rt

    p,c=x["P"],x["STHRP"];p0,c0=x["P_7"],x["STHRP_7"]
    if p<c:out["cost"]="價格仍在短期持有者成本之下" if p0<c0 else "價格比一週前轉弱，已低於短期持有者成本"
    elif p>c:out["cost"]="價格仍在短期持有者成本之上" if p0>c0 else "價格比一週前轉強，已高於短期持有者成本"
    else:out["cost"]="價格與短期持有者成本相同"

    ps=x["cost_pcts"]
    hi=sum(v>0 for v in ps);lo=sum(v<0 for v in ps);eq=sum(v==0 for v in ps)
    cn=lambda n:"零一兩三四"[n]
    if hi==len(ps):out["distance"]="BTC 價格高於全部四項成本"
    elif lo==len(ps):out["distance"]="BTC 價格低於全部四項成本"
    elif eq==len(ps):out["distance"]="BTC 價格與全部四項成本相同"
    elif hi and lo:out["distance"]=f"BTC 價格高於{cn(hi)}項成本，低於{cn(lo)}項"
    elif hi:out["distance"]=f"BTC 價格高於{cn(hi)}項成本，其餘相同"
    else:out["distance"]=f"BTC 價格低於{cn(lo)}項成本，其餘相同"

    l,l0=x["loss"],x["loss_7"]
    ratio=(l/l0-1) if l0 else (0 if l==0 else 1)
    lt=trend(ratio,0,.05,"虧損比一週前增加","虧損比一週前減少","與一週前相近")
    if l>=x["loss_th"]:
        ls="長期持有者仍在大量認賠" if l0>=x["loss_th_7"] else "長期持有者出現大量認賠"
    else:
        ls="長期持有者認賠已回落到門檻下" if l0>=x["loss_th_7"] else "長期持有者認賠未達大量門檻"
    out["loss"]=ls+"，"+lt

    z,z0=x["BBz"],x["BBz_7"]
    sz=lambda v:-1 if v<=-1 else 1 if v>=1 else 0
    if sz(z)==-1:
        base="短期持有者仍在超賣區" if sz(z0)==-1 else "短期持有者進入超賣區"
        zt=trend(z,z0,.1,"超賣程度減輕","超賣程度加重","與一週前相近")
    elif sz(z)==1:
        base="短期持有者仍在過熱區" if sz(z0)==1 else "短期持有者進入過熱區"
        zt=trend(z,z0,.1,"過熱程度加重","過熱程度減輕","與一週前相近")
    else:
        base="短期持有者介於超賣與過熱之間"
        zt=trend(z,z0,.1,"比一週前上升","比一週前下降","與一週前相近")
    out["sth"]=base+"，"+zt

    q,q0=x["PSIP"],x["PSIP_7"]
    base="不到一半的 BTC 處於獲利" if q<50 else "略超過一半的 BTC 處於獲利" if q<60 else "多數 BTC 處於獲利" if q<80 else "絕大多數 BTC 處於獲利"
    out["psip"]=base+"，"+trend(q,q0,1,"比一週前增加","比一週前減少","與一週前相近")

    zone=O.av_zone(x["AVIV"],x["avrow"])[1]
    zone0=O.av_zone(x["AVIV_7"],x["avrow_7"])[1]
    at=trend(x["AVIV"]/x["AVIV_7"]-1,0,.02,"熱度比一週前上升","熱度比一週前下降","與一週前相近")
    out["aviv"]=f"BTC {'仍在' if zone==zone0 else '進入'}{zone}區，"+at

    m,m0=x["MVRVZ"],x["MVRVZ_7"]
    if m<0:base="MVRV Z 仍低於零" if m0<0 else "MVRV Z 已跌到零以下"
    elif m>0:base="MVRV Z 仍高於零" if m0>0 else "MVRV Z 已回到零以上"
    else:base="MVRV Z 正好等於零"
    out["mvrv"]=base+"，"+trend(m,m0,.05,"比一週前上升","比一週前下降","與一週前相近")
    return out

def spread(values,gap,lo=.035,hi=.965):
    if not values:return []
    order=sorted(range(len(values)),key=lambda i:values[i])
    y=[min(hi,max(lo,values[i])) for i in order]
    for _ in range(100):
        changed=False
        for j in range(1,len(y)):
            d=y[j]-y[j-1]
            if d<gap-1e-9:
                shift=(gap-d)/2;y[j-1]-=shift;y[j]+=shift;changed=True
        if y[0]<lo:y[0]=lo;changed=True
        if y[-1]>hi:y[-1]=hi;changed=True
        if not changed:break
    y[0]=max(lo,y[0])
    for j in range(1,len(y)):y[j]=max(y[j],y[j-1]+gap)
    if y[-1]>hi:
        y[-1]=hi
        for j in range(len(y)-2,-1,-1):y[j]=min(y[j],y[j+1]-gap)
    result=[0.]*len(y)
    for j,i in enumerate(order):result[i]=y[j]
    return result

class Card:
    def __init__(self,key,index,name,headline,subtitle,dd):
        self.key=key;self.index=index;self.name=name;self.headline=headline;self.subtitle=subtitle;self.dd=dd
        self.f=plt.figure(figsize=(W,H),dpi=160,facecolor=BG)
        self.ends=[];self.tracked=[]
        self.title=self.text(.04,.43,headline,fontsize=35,fontweight="bold")
        self.text(.04,1.00,subtitle,fontsize=19,color=MUTED)
        self.text(.96,8.67,f"資料日 {dd:%Y/%m/%d}",fontsize=17,color=MUTED,ha="right")
        self.text(.04,8.67,name,fontsize=17,color=MUTED)
    def text(self,x,top,s,**kw):
        o=dict(fontsize=20,va="center",ha="left",color=FG,fontweight="normal");o.update(kw)
        return self.f.text(x,1-top/H,s,**o)
    def axis(self,top=2.02,bottom=8.02,left=.105,right=.965):
        a=self.f.add_axes([left,1-bottom/H,right-left,(bottom-top)/H])
        a.set_facecolor(BG)
        for k,s in a.spines.items():
            s.set_visible(k=="bottom");s.set_color("#333333");s.set_linewidth(.8)
        a.grid(axis="y",color="#252525",lw=.65);a.grid(axis="x",visible=False)
        a.tick_params(axis="both",length=0,labelsize=19,colors="#c6c6c6",pad=7)
        return a
    def twin(self,a):
        b=a.twinx();b.patch.set_visible(False);b.grid(False)
        self.secondary=b
        for s in b.spines.values():s.set_visible(False)
        b.tick_params(axis="y",length=0,labelsize=19,colors="#c6c6c6",pad=7)
        return b
    def line(self,a,sr,color,label,lw=1.0,**kw):
        assert len(sr) and sr.index[-1]<=self.dd
        ln,=a.plot(mdates.date2num(sr.index.to_pydatetime()),sr.values,color=color,lw=lw,label=label,**kw)
        self.tracked.append((a,ln,label))
        return ln
    def colored(self,a,sr,colors,lw=.7):
        assert sr.index[-1]<=self.dd
        x=np.asarray(mdates.date2num(sr.index.to_pydatetime()),dtype=float)
        pts=np.column_stack([x,sr.to_numpy(dtype=float)])
        lc=LineCollection(np.stack([pts[:-1],pts[1:]],axis=1),colors=list(colors[:-1]),linewidths=lw,zorder=3)
        a.add_collection(lc);a.autoscale_view()
        return lc
    def legend(self,items):
        self.f.canvas.draw();renderer=self.f.canvas.get_renderer()
        fw=self.f.bbox.width
        x=.04;y=1.53;gap=.024
        self.legend_artists=[]
        for label,color in items:
            colors=color if isinstance(color,tuple) else (color,)
            for j,colr in enumerate(colors):
                dot=Line2D([x+.0045+j*.014],[1-y/H],transform=self.f.transFigure,marker="o",markersize=8,
                           markerfacecolor=colr,markeredgecolor=colr,linestyle="none")
                self.f.add_artist(dot)
            offset=.018+(len(colors)-1)*.014
            t=self.text(x+offset,y,label,fontsize=19,color="#dedede")
            width=t.get_window_extent(renderer).width/fw
            self.legend_artists.append((dot,t))
            x+=offset+width+gap
    def time(self,a,start,dual=False):
        st=num(start);end=num(self.dd)
        # 橫軸只在最後資料日後留 1% 的小邊距，線尾數值放在圖外。
        a.set_xlim(st,end+(end-st)*.01)
        first=pd.Timestamp(start).year
        years=list(range(first,self.dd.year+1))
        step=3 if len(years)>14 else 2 if len(years)>10 else 1
        ticks=[num(f"{y}-01-01") for y in years[::step]]
        a.xaxis.set_major_locator(tk.FixedLocator(ticks))
        a.xaxis.set_major_formatter(mdates.DateFormatter("%Y"));a.xaxis.set_minor_locator(tk.NullLocator())
    def end(self,a,sr,label,color,primary=False):
        self.ends.append(dict(a=a,date=sr.index[-1],value=float(sr.iloc[-1]),label=label,color=color,primary=primary))
    def finish(self,out):
        f=self.f;f.canvas.draw()
        label_x=None
        if self.ends:
            renderer=f.canvas.get_renderer()
            fw=f.bbox.width
            label_widths=[]
            for e in self.ends:
                t=f.text(0,0,e["label"],fontsize=22 if e["primary"] else 20,
                         fontweight="bold" if e["primary"] else "normal")
                width=t.get_window_extent(renderer).width/fw
                t.remove()
                if e["primary"]:width+=2*.28*22/72/W
                label_widths.append(width)
            lw=max(label_widths)
            sec=getattr(self,"secondary",None)
            sec_w=0.
            if sec is not None:
                lo,hi=sorted(sec.get_ylim())
                for loc,t in zip(sec.get_yticks(),sec.get_yticklabels()):
                    if lo<=loc<=hi and t.get_text():
                        sec_w=max(sec_w,t.get_window_extent(renderer).width/fw)
                sec_w+=7/72/W+.018
            right=.02+.005
            edge=.975-sec_w
            label_start=edge-lw
            plot_right=label_start-.025
            for a in f.axes:
                pos=a.get_position()
                a.set_position([pos.x0,pos.y0,plot_right-pos.x0,pos.height])
            if sec is not None:
                # 右軸移到線尾數值的外側，避免箭頭穿過刻度。
                pos=sec.get_position()
                sec.spines["right"].set_position(("axes",1+(.012+lw+.008)/pos.width))
            self.plot_right=plot_right
            label_x=label_start
            if getattr(self,"risk_bar",None):
                bars,marks=self.risk_bar
                lft=f.axes[0].get_position().x0
                for i,bar in enumerate(bars):
                    bar.set_x(lft+(plot_right-lft)*i/len(bars))
                    bar.set_width((plot_right-lft)/len(bars))
                marks[1].set_x((lft+plot_right)/2)
                marks[2].set_x(plot_right)
            f.canvas.draw()
        groups={}
        for e in self.ends:
            groups.setdefault(tuple(e["a"].get_position().bounds),[]).append(e)
        annotations=[]
        for bounds,es in groups.items():
            ys=[]
            for e in es:
                a=e["a"];pt=a.transData.transform((num(e["date"]),e["value"]))
                ys.append(float(a.transAxes.inverted().transform(pt)[1]))
            height_in=bounds[3]*H
            gap=(.62 if self.key=="cost" else .53 if len(es)>2 else .65)/height_in
            placed=spread(ys,gap,.045,.955)
            for e,y in zip(es,placed):
                a=e["a"];c=e["color"]
                label_color="#a5b4fc" if c.upper() in ["#1E3A8A","#1D4ED8"] else c
                xl=a.transAxes.inverted().transform(a.transData.transform((num(e["date"]),e["value"])))[0]
                box=dict(boxstyle="round,pad=0.28,rounding_size=0.15",facecolor="#111827",edgecolor=label_color,linewidth=.9) if e["primary"] else None
                ann=a.annotate(e["label"],xy=(num(e["date"]),e["value"]),xycoords=a.transData,
                    xytext=((label_x+(.28*22/72/W if e["primary"] else 0)-bounds[0])/bounds[2],y),textcoords=a.transAxes,ha="left",va="center",
                    fontsize=22 if e["primary"] else 20,fontweight="bold" if e["primary"] else "normal",
                    color=label_color,bbox=box,annotation_clip=False,zorder=10,
                    arrowprops=dict(arrowstyle="-|>" if e["primary"] else "-",color=label_color,lw=.9,
                                    shrinkA=4,shrinkB=3,mutation_scale=11))
                a.plot([num(e["date"])],[e["value"]],marker="o",markersize=4.2,color=label_color,
                       markeredgewidth=0,linestyle="none",zorder=9,clip_on=False)
                annotations.append(ann)
        f.canvas.draw();renderer=f.canvas.get_renderer()
        while self.title.get_window_extent(renderer).x1>f.bbox.width*.965 and self.title.get_fontsize()>26:
            self.title.set_fontsize(self.title.get_fontsize()-1);f.canvas.draw()
        issues=[]
        texts=list(f.texts)+annotations
        for a in f.axes:
            texts+=list(a.texts)
            lo,hi=sorted(a.get_xlim())
            for loc,t in zip(a.get_xticks(),a.get_xticklabels()):
                if lo-1e-6<=loc<=hi+1e-6:texts.append(t)
            lo,hi=sorted(a.get_ylim())
            for loc,t in zip(a.get_yticks(),a.get_yticklabels()):
                if lo-1e-6<=loc<=hi+1e-6:texts.append(t)
            texts.append(a.yaxis.label)
        for t in texts:
            if not t.get_visible() or not t.get_text():continue
            bb=t.get_window_extent(renderer)
            if bb.width and (bb.x0< -2 or bb.x1>f.bbox.width+2 or bb.y0< -2 or bb.y1>f.bbox.height+2):
                issues.append(["超出圖片",t.get_text(),[round(v) for v in bb.bounds]])
            if re.search(r"UTC|Asia/|Glassnode|Binance|免責|非投資建議|STH-NUPL|https?://",t.get_text(),re.I) or re.search(JARGON,t.get_text()):
                issues.append(["不應出現的文字",t.get_text()])
        for i,a in enumerate(annotations):
            aa=Text.get_window_extent(a,renderer)
            sec=getattr(self,"secondary",None)
            if sec is not None:
                lo,hi=sorted(sec.get_ylim())
                for loc,t in zip(sec.get_yticks(),sec.get_yticklabels()):
                    if lo<=loc<=hi and t.get_text() and aa.overlaps(t.get_window_extent(renderer)):
                        issues.append(["線尾標籤碰到右軸",a.get_text(),t.get_text()])
            for b in annotations[i+1:]:
                bb=Text.get_window_extent(b,renderer)
                if aa.overlaps(bb):issues.append(["線尾標籤重疊",a.get_text(),b.get_text()])
        widths=[float(l.get_linewidth()) for a in f.axes for l in a.lines]
        widths += [float(w) for a in f.axes for col in a.collections if isinstance(col,LineCollection) for w in np.atleast_1d(col.get_linewidths())]
        assert max(widths or [0])<=1.3,(self.key,max(widths))
        for e in self.ends:
            a=e["a"];lo,hi=a.get_xlim()
            frac=(hi-num(self.dd))/(hi-lo)
            assert 0<=frac<=.015,(self.key,frac)
        for e in self.ends:
            if e["date"]!=self.dd:raise RuntimeError(f"{self.key} 線尾不是資料日：{e['label']} {e['date'].date()}")
        banned=[q for q in issues if q[0]=="不應出現的文字"]
        if banned:raise RuntimeError(f"{self.key} 圖上有不應出現的文字：{banned}")
        for q in issues:print("WARN card",self.key,q,file=sys.stderr)
        name=f"card_{self.index:02d}_{self.key}.png"
        f.savefig(out/name,metadata={"Software":None});plt.close(f)
        return dict(id=self.key,order=self.index,title=self.name,headline=self.headline,subtitle=self.subtitle,
                    data_date=str(self.dd.date()),path=str(out/name))

def _render(raw,A,out):
    dd=A["today"];week=dd-pd.Timedelta(days=7)
    D=raw.loc[:dd].copy()
    loss=series("bv-lth-realized-loss-24h").loc[:dd]
    bal=series("bv-top-balanced").loc[:dd]
    for name,sr in [("bv-lth-realized-loss-24h",loss),("bv-top-balanced",bal)]:
        if dd not in sr.index:raise RuntimeError(f"{name} 沒有資料日 {dd.date()} 的數值")
    S=lambda c,st="2015-01-01":D[c].dropna().loc[st:dd]
    v=lambda c:float(D.loc[dd,c])
    v7=lambda c:float(D[c].dropna().loc[:week].iloc[-1])
    price=v("P")
    costs=[]
    for label,sr in [("平衡價",bal),("已實現價格",D["RP"]),("長期持有者成本",D["LTHRP"]),("短期持有者成本",D["STHRP"])]:
        c=float(sr.loc[dd]);costs.append(dict(name=label,date=str(dd.date()),cost=c,pct=(price/c-1)*100))
    avg=loss.asfreq("D").rolling(7,min_periods=7).mean()
    threshold=avg.rolling(1460,min_periods=365).quantile(.95)
    avg,threshold=avg.loc["2015":dd],threshold.loc["2015":dd]
    high=avg.notna()&threshold.notna()&(avg>=threshold)
    bands=[]
    for day,flag in high.items():
        if flag:
            if bands and (day-bands[-1][1]).days==1:bands[-1][1]=day
            else:bands.append([day,day])
    lv=["AVm2","AVm15","AVm1","AVp1","AVp15","AVp2"]
    x={}
    for k in ["RISK","P","STHRP","BBz","PSIP","AVIV","MVRVZ"]:
        x[k]=v(k);x[k+"_7"]=v7(k)
    x.update(cost_pcts=[c["pct"] for c in costs],loss=float(avg.loc[dd]),loss_7=float(avg.loc[week]),
             loss_th=float(threshold.loc[dd]),loss_th_7=float(threshold.loc[week]),
             avrow={k:v(k) for k in lv},avrow_7={k:v7(k) for k in lv})
    # 缺值會讓比較式默默落到錯的結論句，先擋下。
    for k,val in x.items():
        for q in (val.values() if isinstance(val,dict) else val if isinstance(val,list) else [val]):
            if not math.isfinite(q):raise RuntimeError(f"資料日 {dd.date()} 或 7 日前缺少 {k}")
    heads=conclusions(x)

    have={f.name for f in fm.fontManager.ttflist}
    font=next((f for f in ["Noto Sans CJK TC","Noto Sans CJK JP","Noto Serif CJK TC"] if f in have),None)
    if font is None:raise RuntimeError("找不到中文字型")
    plt.rcParams.update({"font.family":[font],"font.size":19,"font.weight":"normal",
        "text.color":FG,"axes.labelcolor":FG,"xtick.color":MUTED,"ytick.color":MUTED,
        "lines.linewidth":1,"figure.facecolor":BG,"axes.facecolor":BG,"savefig.facecolor":BG,
        "legend.frameon":False,"axes.unicode_minus":False})
    usd=tk.FuncFormatter(lambda val,_:money(val))
    X=lambda sr:mdates.date2num(sr.index.to_pydatetime())
    cards=[]
    def new(key,name,sub):
        c=Card(key,len(cards)+1,name,heads[key],sub,dd);cards.append(c);return c

    p=S("P");r=S("RISK")
    c=new("risk","風險指標","左軸為 BTC 風險值，右軸為 BTC 價格，價格每格按倍數增加")
    ar=c.axis(bottom=6.95,right=.88);bp=c.twin(ar)
    c.line(bp,p,"#ffffff","價格",lw=1.0)
    bp.set_yscale("log");bp.set_ylim(p.min()*.8,p.max()*1.3)
    bp.yaxis.set_major_locator(tk.FixedLocator([300,1000,3000,10000,30000,100000]))
    bp.yaxis.set_minor_locator(tk.NullLocator());bp.yaxis.set_major_formatter(usd)
    ar.set_zorder(bp.get_zorder()+1);ar.patch.set_visible(False)
    rc=[risk_color(q) for q in r.rolling(2,min_periods=1).mean()]
    risklc=c.colored(ar,r,rc,.7)
    ar.set_ylim(0,1);ar.set_yticks([0,.2,.4,.6,.8,1])
    c.time(ar,"2015-01-01",dual=True)
    c.legend([("風險值","#60a5fa"),("BTC 價格","#ffffff")])
    c.end(ar,r,f"{r.iloc[-1]:.2f}",risk_color(r.iloc[-1]),True)
    c.end(bp,p,money(p.iloc[-1]),"#ffffff",True)
    # 色帶會在完成排版後對齊圖表。
    left,right=.105,.88
    risk_bars=[]
    for i,(_,color) in enumerate(ZONES):
        risk_bar=Rectangle((left+(right-left)*i/10,1-7.88/H),(right-left)/10,.15/H,
                                 transform=c.f.transFigure,facecolor=color,edgecolor="none")
        c.f.add_artist(risk_bar);risk_bars.append(risk_bar)
    marks=[c.text(left,8.14,"0  低風險",fontsize=16,color=MUTED),
           c.text((left+right)/2,8.14,"0.5",fontsize=16,color=MUTED,ha="center"),
           c.text(right,8.14,"1  高風險",fontsize=16,color=MUTED,ha="right")]
    c.risk_bar=(risk_bars,marks)

    c=new("cost","成本帶總覽","BTC 價格與不同持有者的平均成本，價格每格按倍數增加")
    ac=c.axis()
    cp=S("P","2018-01-01");c.line(ac,cp,"#ffffff","價格",lw=1.15,zorder=5)
    costlines=[("STHRP","#f472b6","短期持有者成本","短期"),("TMM","#9d86ff","真實市場均價","真實均價"),
               ("RP","#f5a623","已實現價格","已實現"),("LTHRP","#2dd4bf","長期持有者成本","長期")]
    for k,col,lab,_ in costlines:c.line(ac,S(k,"2018-01-01"),col,lab,lw=1.05)
    ac.set_yscale("log");ac.yaxis.set_major_locator(tk.FixedLocator([3000,10000,30000,100000]))
    ac.yaxis.set_major_formatter(usd);ac.yaxis.set_minor_locator(tk.NullLocator())
    low=pd.Timestamp(A["cur"]["low"])
    if low<=dd:
        ac.axvline(num(low),color="#94a3b8",ls=":",lw=.8)
        ac.annotate("這輪低點",(num(low),.035),xycoords=("data","axes fraction"),xytext=(-8,0),textcoords="offset points",
                    ha="right",va="bottom",color="#d4d4d4",fontsize=18)
    else:print(f"WARN card cost：這輪低點 {low.date()} 晚於資料日 {dd.date()}，不畫低點標記",file=sys.stderr)
    c.time(ac,"2018-01-01")
    c.legend([("BTC 價格","#ffffff")]+[(lab,col) for _,col,lab,_ in costlines])
    c.end(ac,cp,"BTC "+money(cp.iloc[-1]),"#ffffff",True)
    for k,col,lab,short in costlines:c.end(ac,S(k,"2018-01-01"),short+" "+money(D.loc[dd,k]),col)

    c=new("distance","成本帶距離",f"BTC 當日收盤 {money(price)} 與同日四項成本比較")
    ad=c.axis(top=2.0,bottom=8.05,left=.04,right=.96);ad.set_xlim(0,1);ad.set_ylim(0,4);ad.axis("off")
    neg=max([0]+[-q["pct"] for q in costs]);positive=max([0]+[q["pct"] for q in costs])
    total=neg+positive or 1;zero=.02+.96*neg/total
    for i,q in enumerate(costs):
        yy=3-i;pct=q["pct"];col=GREEN if pct>=0 else RED
        wording="相同" if abs(pct)<.05 else f"{'高' if pct>0 else '低'} {abs(pct):.1f}%"
        ad.text(0,yy+.70,q["name"]+"   "+money(q["cost"]),va="center",fontsize=24,color=FG,zorder=6,bbox=dict(facecolor=BG,edgecolor="none",pad=2))
        ad.text(1,yy+.70,wording,va="center",ha="right",fontsize=25,fontweight="bold",color=col)
        ad.barh(yy+.25,pct/total*.96,left=zero,height=.30,color=col,edgecolor="none",zorder=3)
    for i in range(4):
        ad.plot([zero,zero],[i+.03,i+.47],color="#cbd5e1",lw=.9,zorder=4)
    c.legend([("價格高於成本",GREEN),("價格低於成本",RED)])

    c=new("loss","長期持有者實現虧損","長期持有者每日認賠金額的 7 日平均，紅色標出過去 4 年少見的大量認賠")
    al=c.axis()
    for a,b in bands:al.axvspan(num(a)-.5,num(b)+.5,color="#ef4444",alpha=.22,lw=0)
    avloss=avg.dropna()/1e8;th=threshold.dropna()/1e8
    c.line(al,avloss,"#fb923c","7 日平均虧損",lw=1)
    c.line(al,th,"#d4d4d4","大量認賠門檻",lw=.85,ls="--")
    al.set_yscale("symlog",linthresh=.1);al.set_ylim(0,max(100,float(avloss.max())*1.15))
    al.yaxis.set_major_locator(tk.FixedLocator([0,.1,1,10,100]))
    al.yaxis.set_major_formatter(tk.FuncFormatter(lambda val,_:f"{val:g}"));al.yaxis.set_minor_locator(tk.NullLocator())
    al.set_ylabel("億美元，上方刻度較壓縮",fontsize=18,color=MUTED,labelpad=10)
    c.time(al,"2015-01-01")
    c.legend([("7 日平均虧損","#fb923c"),("大量認賠門檻","#d4d4d4"),("大量認賠期間","#ef4444")])
    c.end(al,avloss,f"{avloss.iloc[-1]:.2f} 億","#fb923c",True)
    c.end(al,th,f"{th.iloc[-1]:.2f} 億","#d4d4d4")

    c=new("sth","短期持有者偏離度","上圖為短期持有者的獲利或虧損情況，下圖為短期價格波動")
    a1=c.axis(top=2.02,bottom=5.30);a2=c.axis(top=5.66,bottom=8.02)
    sm=S("STHMVRV","2018-01-01")
    c.line(a1,sm,"#f44870","STH MVRV",lw=.7,zorder=4)
    sig=[("SMp2","#e57373","+2σ"),("SMp1","#f5a623","+1σ"),("SMmean","#cbd5e1","均值"),
         ("SMm1","#60a5fa","−1σ"),("SMm2","#34d399","−2σ")]
    for k,col,lab in sig:c.line(a1,S(k,"2018-01-01"),col,lab,lw=.65,ls="--",alpha=.9)
    a1.axhline(1,color="#e2e8f0",ls=":",lw=.7,alpha=.55)
    z=S("BBz","2018-01-01")
    c.line(a2,z,"#e0a060","布林帶振盪值",lw=.7)
    a2.fill_between(X(z),0,z.values,color=(180/255,100/255,40/255,.25),lw=0)
    a2.fill_between(X(z),1,z.values,where=z.values>1,color="#f44870",alpha=.5,lw=0)
    a2.fill_between(X(z),-1,z.values,where=z.values<-1,color="#30c070",alpha=.5,lw=0)
    for y,col,ls_ in [(1,"#f44870","-"),(-1,"#30c070","-"),(0,"#a3a3a3","--")]:
        a2.axhline(y,color=col,ls=ls_,lw=.7,alpha=.8)
    c.time(a1,"2018-01-01");c.time(a2,"2018-01-01");a1.tick_params(axis="x",labelbottom=False)
    c.legend([("STH MVRV","#f44870"),("均值","#cbd5e1"),
                  ("常見區間",("#f5a623","#60a5fa")),("極端區間",("#e57373","#34d399")),
                  ("振盪值","#e0a060")])
    c.end(a1,sm,f"{sm.iloc[-1]:.2f}","#f44870",True)
    c.end(a2,z,f"{z.iloc[-1]:.2f}","#e0a060",True)

    c=new("psip","獲利供給占比","價格高於鏈上成本的 BTC 占全市場供應量比例")
    aps=c.axis();ps=S("PSIP")
    aps.fill_between(X(ps),0,100,where=ps.values<50,color="#26c6da",alpha=.20,lw=0)
    c.line(aps,ps,"#26c6da","全市場",lw=1)
    aps.axhline(50,color="#d4d4d4",ls="--",lw=.8,alpha=.8);aps.set_ylim(0,102)
    aps.set_yticks([0,20,40,60,80,100]);aps.yaxis.set_major_formatter(tk.FuncFormatter(lambda val,_:f"{val:.0f}%"))
    c.time(aps,"2015-01-01");c.legend([("全市場獲利供給","#26c6da"),("低於五成的期間","#16717a"),("五成","#d4d4d4")])
    c.end(aps,ps,f"{ps.iloc[-1]:.1f}%","#26c6da",True)

    c=new("aviv","AVIV 溫度","BTC 活躍投資人的估值熱度，背景色帶依歷史常見範圍劃分")
    aa=c.axis();B=D[lv].dropna().loc["2015-01-01":dd]
    edges=[B[lv[0]]*0+1e-3]+[B[k] for k in lv]+[B[lv[-1]]*0+50]
    for i,(_,col,lab) in enumerate(O.AV_Z):
        aa.fill_between(X(B),edges[i],edges[i+1],color=col,alpha=.13,lw=0)
    av=S("AVIV");RR=D[lv].reindex(av.index).ffill()
    avlc=c.colored(aa,av,[O.av_zone(av.iloc[i],RR.iloc[i])[0] for i in range(len(av))],.7)
    aa.set_yscale("log");aa.set_ylim(max(.3,av.min()*.8),av.max()*1.25)
    aa.axhline(1,color="#e2e8f0",ls="--",lw=.8,alpha=.65)
    aa.yaxis.set_major_locator(tk.FixedLocator([.4,.5,.6,.8,1,1.5,2,3]));aa.yaxis.set_minor_locator(tk.NullLocator())
    aa.yaxis.set_major_formatter(tk.FuncFormatter(lambda val,_:f"{val:g}"))
    c.time(aa,"2015-01-01");c.legend([(lab,col) for _,col,lab in O.AV_Z])
    c.end(aa,av,f"{av.iloc[-1]:.2f}",O.av_zone(av.iloc[-1],RR.iloc[-1])[0],True)

    c=new("mvrv","MVRV Z 分數","左軸為 BTC 市值與實現市值，每格按 100 倍增加；右軸為市值偏離成本的程度")
    am=c.axis(right=.92);bm=c.twin(am)
    mc=S("MCAP","2011-01-01");rcp=S("RCAP","2011-01-01");mz=S("MVRVZ","2011-01-01")
    c.line(am,mc,"#4a90e2","BTC 市值",lw=1)
    c.line(am,rcp,"#f5a623","BTC 實現市值",lw=1)
    am.set_yscale("log");am.yaxis.set_major_locator(tk.FixedLocator([1e6,1e8,1e10,1e12]))
    am.yaxis.set_minor_locator(tk.NullLocator())
    am.yaxis.set_major_formatter(tk.FuncFormatter(lambda val,_:{1e6:"$1M",1e8:"$100M",1e10:"$10B",1e12:"$1T"}.get(val,"")))
    c.line(bm,mz,"#e57373","MVRV Z 分數",lw=.7,zorder=4)
    bm.set_ylim(-2,10);bm.set_yticks([-2,0,2,4,6,8,10])
    bm.axhline(0,color="#e2e8f0",ls="--",lw=.8,alpha=.45)
    c.time(am,"2011-01-01",dual=True)
    c.legend([("BTC 市值","#4a90e2"),("BTC 實現市值","#f5a623"),("MVRV Z 分數","#e57373")])
    c.end(bm,mz,f"Z {mz.iloc[-1]:.2f}","#e57373",True)
    c.end(am,mc,cap(mc.iloc[-1]),"#4a90e2")
    c.end(am,rcp,cap(rcp.iloc[-1]),"#f5a623")
    if [c.key for c in cards]!=CARD_IDS:raise RuntimeError("卡片順序不符")
    return [c.finish(out) for c in cards]

def produce_cards(D,A,imgdir):
    """產生 imgdir/cards/card_0N_<id>.png（1920x1440），回傳依順序排列的 8 筆資料。失敗時清掉這 8 個檔並丟出例外。"""
    out=Path(imgdir)/"cards";out.mkdir(parents=True,exist_ok=True)
    files=[out/f"card_{i:02d}_{k}.png" for i,k in enumerate(CARD_IDS,1)]
    def clear():
        for f in files:f.unlink(missing_ok=True)
    clear();before=set(plt.get_fignums())
    try:
        # 與 onchain_six.charts() 的全域樣式互不影響。
        with matplotlib.rc_context():
            matplotlib.rcdefaults()
            return _render(D,A,out)
    except Exception:
        clear();raise
    finally:
        for n in set(plt.get_fignums())-before:plt.close(n)
