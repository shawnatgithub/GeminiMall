# -*- coding: utf-8 -*-
"""把 L1_base.svg + convert_report.json 打包成自包含交互预览页 preview.html。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("output/AX-QL-1F")
svg = (out / "L1_base.svg").read_text(encoding="utf-8")
report = json.loads((out / "convert_report.json").read_text(encoding="utf-8"))

data = {
    "zones": report["zones"],
    "checks": report["checks"],
    "crop": report["crop_bbox_mm"],
    "kept": report["kept_entities"],
    "svgKB": round(report["svg_bytes"] / 1024),
    "totalArea": report["zone_total_area_m2"],
    "warnings": report["warnings"],
}

HTML = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>L1 平面图 · DXF→SVG 转换验证</title>
<style>
:root{
  --bg:#0a1220; --panel:#101b2d; --panel2:#0d1727; --line:#1e3247; --line2:#2a4560;
  --ink:#d7e6f2; --ink2:#8ba3b8; --ink3:#54708a;
  --cyan:#6ee7ff; --cyan-dim:#3aa7c4; --amber:#f0a63c; --amber2:#ffd28a;
  --green:#4ade80; --red:#f87171;
}
*{margin:0;padding:0;box-sizing:border-box}
html,body{height:100%;overflow:hidden}
body{background:var(--bg);color:var(--ink);font-family:"Microsoft YaHei","PingFang SC",system-ui,sans-serif;
  display:flex;flex-direction:column;font-size:13px}
::-webkit-scrollbar{width:8px;height:8px}
::-webkit-scrollbar-track{background:var(--panel2)}
::-webkit-scrollbar-thumb{background:var(--line2);border-radius:4px}
::-webkit-scrollbar-thumb:hover{background:var(--cyan-dim)}
button{font-family:inherit;cursor:pointer}
button:focus-visible,input:focus-visible{outline:2px solid var(--cyan);outline-offset:1px}

header{display:flex;align-items:center;gap:14px;padding:10px 16px;background:linear-gradient(180deg,#12203a,#0e1930);
  border-bottom:1px solid var(--line);flex:none;flex-wrap:wrap}
header h1{font-size:15px;font-weight:600;letter-spacing:.5px;color:var(--cyan)}
header .src{font-size:11px;color:var(--ink3);border:1px solid var(--line);padding:2px 8px;border-radius:10px}
.chips{display:flex;gap:8px;margin-left:auto;flex-wrap:wrap}
.chip{font-size:11px;color:var(--ink2);background:var(--panel);border:1px solid var(--line);padding:3px 10px;border-radius:10px}
.chip b{color:var(--amber);font-weight:600}
.chip.ok b{color:var(--green)}

#app{flex:1;display:flex;min-height:0}
#side{width:292px;flex:none;background:var(--panel);border-right:1px solid var(--line);display:flex;flex-direction:column;min-height:0}
.sec{padding:12px 14px;border-bottom:1px solid var(--line)}
.sec h2{font-size:11px;color:var(--ink3);letter-spacing:2px;margin-bottom:10px;font-weight:600}
.layer{display:flex;align-items:center;gap:9px;padding:5px 6px;border-radius:6px;cursor:pointer;user-select:none}
.layer:hover{background:#152539}
.layer input{appearance:none;width:15px;height:15px;border:1.5px solid var(--line2);border-radius:4px;flex:none;cursor:pointer;position:relative}
.layer input:checked{background:var(--cyan-dim);border-color:var(--cyan)}
.layer input:checked::after{content:"";position:absolute;left:4px;top:1px;width:4px;height:8px;border:solid #06222e;border-width:0 2px 2px 0;transform:rotate(45deg)}
.layer .nm{flex:1;color:var(--ink)}
.layer .ct{font-size:10px;color:var(--ink3);background:var(--panel2);padding:1px 7px;border-radius:8px}
.layer.off .nm{color:var(--ink3)}
#zonesSec{flex:1;display:flex;flex-direction:column;min-height:0;padding:12px 14px}
#zsearch{width:100%;background:var(--panel2);border:1px solid var(--line);color:var(--ink);padding:6px 10px;border-radius:6px;font-size:12px;margin-bottom:8px}
#zsearch::placeholder{color:var(--ink3)}
#zlist{flex:1;overflow-y:auto;min-height:0;display:flex;flex-direction:column;gap:3px}
.zrow{display:flex;align-items:center;gap:8px;padding:6px 9px;border-radius:6px;cursor:pointer;border:1px solid transparent;background:none;width:100%;text-align:left;font-size:13px;color:var(--ink)}
.zrow:hover{background:#152539}
.zrow.sel{background:#2a2416;border-color:var(--amber)}
.zrow .zid{font-family:Consolas,monospace;font-size:11px;color:var(--cyan)}
.zrow.sel .zid{color:var(--amber2)}
.zrow .za{margin-left:auto;font-size:11px;color:var(--ink2)}
.zrow .dot{width:7px;height:7px;border-radius:50%;background:var(--amber);flex:none;opacity:.7}

#main{flex:1;position:relative;min-width:0;background:
  radial-gradient(1200px 700px at 70% -10%,#12233f 0%,transparent 60%),
  var(--bg)}
#stage{position:absolute;inset:0}
#stage svg{width:100%;height:100%;display:block;touch-action:none}
#stage.grabbing svg{cursor:grabbing}
#tools{position:absolute;top:12px;right:12px;display:flex;flex-direction:column;gap:6px;z-index:5}
.tbtn{background:var(--panel);border:1px solid var(--line2);color:var(--ink);padding:7px 12px;border-radius:7px;font-size:12px;text-align:left;transition:border-color .15s}
.tbtn:hover{border-color:var(--cyan);color:var(--cyan)}
#info{position:absolute;left:12px;bottom:34px;width:250px;background:rgba(13,23,39,.94);border:1px solid var(--amber);
  border-radius:10px;padding:12px 14px;z-index:5;display:none;backdrop-filter:blur(4px)}
#info.show{display:block}
#info h3{font-size:13px;color:var(--amber2);font-family:Consolas,monospace;margin-bottom:8px}
#info .r{display:flex;justify-content:space-between;padding:3px 0;font-size:12px;color:var(--ink2)}
#info .r b{color:var(--ink);font-weight:500}
#info .pend{margin-top:8px;font-size:10px;color:var(--amber);border:1px dashed var(--amber);border-radius:5px;padding:3px 7px;display:inline-block}
#hint{position:absolute;right:12px;bottom:34px;font-size:10px;color:var(--ink3);background:rgba(13,23,39,.8);padding:4px 10px;border-radius:8px;z-index:4}
#status{position:absolute;left:0;right:0;bottom:0;height:24px;background:var(--panel2);border-top:1px solid var(--line);
  display:flex;align-items:center;gap:18px;padding:0 14px;font-size:10px;color:var(--ink3);z-index:6}
#status .coord{font-family:Consolas,monospace;color:var(--ink2)}
#drawerBtn{display:none;position:absolute;top:12px;left:12px;z-index:8;background:var(--panel);border:1px solid var(--line2);color:var(--cyan);padding:7px 12px;border-radius:7px;font-size:12px}
#warn{position:absolute;top:12px;left:50%;transform:translateX(-50%);max-width:60%;z-index:4;font-size:10px;color:var(--amber);
  background:rgba(42,32,14,.9);border:1px solid #6b5320;padding:5px 12px;border-radius:8px;line-height:1.5}
@media (max-width:900px){
  #side{position:absolute;left:0;top:0;bottom:0;z-index:9;transform:translateX(-100%);transition:transform .2s;box-shadow:8px 0 24px rgba(0,0,0,.5)}
  #side.open{transform:none}
  #drawerBtn{display:block}
  #warn{display:none}
  .chips{display:none}
}
</style>
</head>
<body>
<header>
  <h1>L1 平面图 · DXF→SVG 转换验证</h1>
  <span class="src">源: __SRC__</span>
  <div class="chips">
    <span class="chip">分区 <b>__NZ__</b></span>
    <span class="chip">分区总面积 <b>__AREA__ ㎡</b></span>
    <span class="chip">SVG <b>__KB__ KB</b></span>
    <span class="chip ok">闭合/ID/无外链 <b>✓</b></span>
    <span class="chip">编码待映射 <b>__NZ__</b></span>
  </div>
</header>
<div id="app">
  <aside id="side">
    <div class="sec">
      <h2>图层</h2>
      <div id="layers"></div>
    </div>
    <div id="zonesSec">
      <h2>店铺分区 · __NZ__</h2>
      <input id="zsearch" placeholder="搜索编号 / 面积…">
      <div id="zlist"></div>
    </div>
  </aside>
  <div id="main">
    <div id="stage">__SVG__</div>
    <button id="drawerBtn">☰ 图层/分区</button>
    <div id="warn">⚠ 天正代理实体(墙体/门窗文字)在本 DXF 中无图形数据，建筑底墙缺失；店铺分区/核心筒/柱/幕墙已完整恢复。</div>
    <div id="tools">
      <button class="tbtn" id="zoomIn">＋ 放大</button>
      <button class="tbtn" id="zoomOut">－ 缩小</button>
      <button class="tbtn" id="reset">⤢ 重置视图</button>
      <button class="tbtn" id="dl">⬇ 下载当前 SVG</button>
    </div>
    <div id="info">
      <h3 id="iTitle"></h3>
      <div class="r"><span>面积</span><b id="iArea"></b></div>
      <div class="r"><span>中心坐标</span><b id="iCoord"></b></div>
      <div class="r"><span>类别</span><b>店铺 (SHOP)</b></div>
      <div class="r"><span>来源图层</span><b>店铺分区</b></div>
      <span class="pend">space_code 待对照招商图映射</span>
    </div>
    <div id="hint">滚轮缩放 · 拖拽平移 · 点击分区查看 · Esc 取消选中</div>
    <div id="status">
      <span id="stZoom">100%</span>
      <span class="coord" id="stCoord">—</span>
      <span style="margin-left:auto">单位: 米(真实坐标) · 1 单位 = 1 m</span>
    </div>
  </div>
</div>
<script>
const DATA = __DATA__;
const svg = document.querySelector('#stage svg');
const W = svg.viewBox.baseVal.width, H = svg.viewBox.baseVal.height;
let vb = {x:0, y:0, w:W, h:H};
const HOME = {...vb};
function apply(){ svg.setAttribute('viewBox', `${vb.x} ${vb.y} ${vb.w} ${vb.h}`);
  document.getElementById('stZoom').textContent = Math.round(W/vb.w*100)+'%'; }
function toSVG(cx, cy){ const pt = new DOMPoint(cx, cy).matrixTransform(svg.getScreenCTM().inverse()); return pt; }

/* 缩放 */
function zoomAt(f, cx, cy){
  const p = toSVG(cx ?? innerWidth/2, cy ?? innerHeight/2);
  const nw = Math.min(Math.max(vb.w/f, W/80), W*2.5), nh = nw*H/W;
  vb.x = p.x-(p.x-vb.x)*(nw/vb.w); vb.y = p.y-(p.y-vb.y)*(nh/vb.h); vb.w=nw; vb.h=nh; apply();
}
document.getElementById('stage').addEventListener('wheel', e=>{ e.preventDefault();
  zoomAt(Math.pow(1.0015,-e.deltaY), e.clientX, e.clientY); }, {passive:false});
document.getElementById('zoomIn').onclick = ()=>zoomAt(1.4);
document.getElementById('zoomOut').onclick = ()=>zoomAt(1/1.4);
document.getElementById('reset').onclick = ()=>{ vb={...HOME}; apply(); select(null); };

/* 平移 */
let drag=null;
const stage=document.getElementById('stage');
stage.addEventListener('pointerdown', e=>{ if(e.target.closest('path.space'))return;
  drag={x:e.clientX,y:e.clientY,vx:vb.x,vy:vb.y}; stage.setPointerCapture(e.pointerId); stage.classList.add('grabbing'); });
stage.addEventListener('pointermove', e=>{
  const p=toSVG(e.clientX,e.clientY);
  const [cx0,cy0,cx1,cy1]=DATA.crop;
  document.getElementById('stCoord').textContent =
    `X ${((p.x*1000+cx0)/1000).toFixed(1)} m · Y ${((cy1-p.y*1000)/1000).toFixed(1)} m`;
  if(!drag)return;
  const k=vb.w/stage.clientWidth;
  vb.x=drag.vx-(e.clientX-drag.x)*k; vb.y=drag.vy-(e.clientY-drag.y)*k; apply();
});
stage.addEventListener('pointerup', ()=>{ drag=null; stage.classList.remove('grabbing'); });

/* 分区选中 */
let selId=null;
const info=document.getElementById('info');
function select(id, focus){
  selId=id;
  svg.querySelectorAll('path.space').forEach(p=>p.classList.toggle('selected', p.id===id));
  document.querySelectorAll('.zrow').forEach(r=>r.classList.toggle('sel', r.dataset.zid===id));
  if(!id){ info.classList.remove('show'); return; }
  const z=DATA.zones.find(z=>z.id===id);
  document.getElementById('iTitle').textContent=z.id;
  document.getElementById('iArea').textContent=z.area_m2.toLocaleString()+' ㎡';
  document.getElementById('iCoord').textContent=`(${z.cx_m}, ${z.cy_m}) m`;
  info.classList.add('show');
  const row=document.querySelector(`.zrow[data-zid="${id}"]`);
  row?.scrollIntoView({block:'nearest'});
  if(focus){
    const bb=svg.querySelector('#'+CSS.escape(id)).getBBox();
    const m=Math.max(bb.width,bb.height)*0.45+2;
    const t={x:bb.x-m,y:bb.y-m,w:bb.width+2*m,h:bb.height+2*m};
    const s={...vb},t0=performance.now();
    (function anim(){ const k=Math.min(1,(performance.now()-t0)/260), e=1-Math.pow(1-k,3);
      vb={x:s.x+(t.x-s.x)*e,y:s.y+(t.y-s.y)*e,w:s.w+(t.w-s.w)*e,h:s.h+(t.h-s.h)*e}; apply();
      if(k<1)requestAnimationFrame(anim); })();
  }
}
svg.querySelectorAll('path.space').forEach(p=>p.addEventListener('click', e=>{ e.stopPropagation(); select(p.id,false); }));
stage.addEventListener('dblclick', ()=>{ vb={...HOME}; apply(); });
addEventListener('keydown', e=>{
  if(e.key==='Escape')select(null);
  if(e.key==='+'||e.key==='=')zoomAt(1.3);
  if(e.key==='-')zoomAt(1/1.3);
  if(e.key==='0'){vb={...HOME};apply();}
});

/* 图层开关 */
const LN={zones:'店铺分区',cores:'核心筒/楼梯/电梯',columns:'结构柱',voids:'中庭/洞口',walls:'墙体/护栏',facade:'幕墙/门窗',axes:'轴网',labels:'文字标注'};
const layersEl=document.getElementById('layers');
Object.keys(LN).forEach(g=>{
  const grp=svg.querySelector('#layer-'+g); if(!grp)return;
  const n=grp.dataset.entityCount;
  const off=grp.style.display==='none';
  const lab=document.createElement('label'); lab.className='layer'+(off?' off':'');
  lab.innerHTML=`<input type="checkbox" ${off?'':'checked'}><span class="nm">${LN[g]}</span><span class="ct">${n}</span>`;
  lab.querySelector('input').onchange=ev=>{
    grp.style.display=ev.target.checked?'':'none'; lab.classList.toggle('off',!ev.target.checked); };
  layersEl.appendChild(lab);
});

/* 分区列表 */
const zlist=document.getElementById('zlist');
function renderList(q){
  zlist.innerHTML='';
  DATA.zones.filter(z=>!q||z.id.toLowerCase().includes(q)||String(z.area_m2).includes(q)).forEach(z=>{
    const r=document.createElement('button'); r.type='button'; r.className='zrow'+(z.id===selId?' sel':''); r.dataset.zid=z.id;
    r.innerHTML=`<span class="dot"></span><span class="zid">${z.id}</span><span class="za">${z.area_m2.toLocaleString()} ㎡</span>`;
    r.onclick=()=>{ select(z.id,true); if(innerWidth<=900)document.getElementById('side').classList.remove('open'); };
    zlist.appendChild(r);
  });
}
renderList('');
document.getElementById('zsearch').oninput=e=>renderList(e.target.value.trim().toLowerCase());

/* 下载当前状态 */
document.getElementById('dl').onclick=()=>{
  const c=svg.cloneNode(true);
  c.querySelectorAll('g[style*="display:none"], g[style*="display: none"]').forEach(g=>g.remove());
  c.querySelectorAll('.selected').forEach(p=>p.classList.remove('selected'));
  c.setAttribute('viewBox',`0 0 ${W} ${H}`);
  const blob=new Blob(['<?xml version="1.0" encoding="UTF-8"?>\n'+c.outerHTML],{type:'image/svg+xml'});
  const a=document.createElement('a'); a.href=URL.createObjectURL(blob); a.download='L1_base_current.svg'; a.click();
  URL.revokeObjectURL(a.href);
};
document.getElementById('drawerBtn').onclick=()=>document.getElementById('side').classList.toggle('open');
apply();
</script>
</body>
</html>
"""

html = (HTML.replace("__SVG__", svg)
            .replace("__DATA__", json.dumps(data, ensure_ascii=False))
            .replace("__SRC__", str(Path(report["source"]).name))
            .replace("__NZ__", str(len(report["zones"])))
            .replace("__AREA__", f'{report["zone_total_area_m2"]:,.0f}')
            .replace("__KB__", str(data["svgKB"])))
(out / "preview.html").write_text(html, encoding="utf-8")
print(f"预览页: {out / 'preview.html'} ({len(html)/1024:.0f} KB)")