"""Self-contained browser player; audio clock is the only playback clock."""
import base64
import json
import io
import wave
import streamlit.components.v1 as components


def score_player(audio, hits, bpm, origin, resolution):
    with wave.open(io.BytesIO(audio)) as w:
        duration = w.getnframes() / w.getframerate()
    step = 240 / bpm / resolution
    cells = {}
    for h in hits:
        i = round((h.time-origin)/step)
        if i >= 0:
            cells.setdefault(i, set()).add(h.lane)
    data = json.dumps(dict(cells={i:sorted(v) for i,v in cells.items()},
                           step=step, origin=origin, resolution=resolution,
                           bars=max(1, max(cells, default=0)//resolution+1,
                                    __import__('math').ceil((duration-origin)/(step*resolution)))))
    html = '''<!doctype html><meta charset="utf-8"><style>
    body{font:15px system-ui;color:#182333;margin:0;background:#fff} audio{width:100%}
    #controls{position:sticky;top:0;background:white;padding:12px;z-index:2;border-bottom:1px solid #ddd}
    #score{height:430px;overflow:auto;padding:12px;box-sizing:border-box} svg{display:block;width:100%;height:auto;margin-bottom:12px} .active{fill:#dbeafe} button,select{padding:5px;margin:4px} .note{cursor:pointer}
    </style><div id="controls"><audio id="audio" controls preload="metadata" src="data:audio/wav;base64,AUDIO"></audio>
    <label>Speed <select id="speed"><option>.5</option><option>.75</option><option selected>1</option><option>1.25</option></select></label>
    <label><input id="follow" type="checkbox" checked> Follow playback</label> <span id="position"></span><br><small>Click any beat or note to seek. BD = kick · SD = snare · HH = hi-hat. Fixed-grid percussion preview.</small></div><div id="score"></div>
    <script>
    const d=DATA, a=document.getElementById('audio'), score=document.getElementById('score');
    const ns='http://www.w3.org/2000/svg', rows=[], highlights=[];
    function el(parent,tag,attrs,text){const e=document.createElementNS(ns,tag);for(const [k,v] of Object.entries(attrs))e.setAttribute(k,v);if(text!==undefined)e.textContent=text;parent.appendChild(e);return e;}
    const ys={BD:104,FT:92,LT:86,MT:74,HT:68,SD:80,SS:80,RC:62,HH:56,OH:56,CC:50,RB:62,PH:116,CH:44,SP:44};
    const cym=new Set(['RC','HH','OH','CC','RB','PH','CH','SP']);
    const perRow=2, width=960, left=52, barWidth=448, gap=barWidth/d.resolution;
    for(let b=0;b<d.bars;b+=perRow){
      const s=el(score,'svg',{viewBox:'0 0 960 150',role:'img','aria-label':`Bars ${b+1} to ${Math.min(b+2,d.bars)}`});rows.push(s);
      for(let y=62;y<=110;y+=12)el(s,'line',{x1:30,x2:948,y1:y,y2:y,stroke:'#283344','stroke-width':1});
      el(s,'text',{x:8,y:90,'font-size':24},'Ⅱ');
      for(let j=0;j<perRow && b+j<d.bars;j++){
        const x0=left+j*barWidth;el(s,'text',{x:x0,y:19,'font-size':13,fill:'#526174'},`Bar ${b+j+1}`);
        el(s,'line',{x1:x0,x2:x0,y1:62,y2:110,stroke:'#283344'});
        for(let k=0;k<d.resolution;k++){
          const i=(b+j)*d.resolution+k,x=x0+(k+.5)*gap;
          const rect=el(s,'rect',{x:x-gap/2,y:25,width:gap,height:105,fill:'transparent'});highlights[i]=rect;
          const seek=()=>{a.currentTime=Math.max(0,Math.min(a.duration||Infinity,d.origin+i*d.step));};rect.addEventListener('click',seek);
          if(k%(d.resolution/4)===0)el(s,'text',{x,y:140,'text-anchor':'middle','font-size':12,fill:'#65748b','pointer-events':'none'},String(k/(d.resolution/4)+1));
          const lanes=(d.cells[i]||[]).filter(l=>l in ys);if(!lanes.length)continue;
          const g=el(s,'g',{class:'note',stroke:'#182333',fill:'#182333'});g.addEventListener('click',seek);
          for(const l of lanes){const y=ys[l];if(cym.has(l)){el(g,'path',{d:`M${x-4} ${y-4}l8 8m0 -8l-8 8`,fill:'none','stroke-width':1.8});if(l==='OH')el(g,'circle',{cx:x,cy:y,r:7,fill:'none'});}else el(g,'ellipse',{cx:x,cy:y,rx:5,ry:3.5,transform:`rotate(-20 ${x} ${y})`});}
          const top=Math.min(...lanes.map(l=>ys[l])),bottom=Math.max(...lanes.map(l=>ys[l]));
          el(g,'line',{x1:x+5,x2:x+5,y1:bottom,y2:top-24,'stroke-width':1.4});
          for(let f=0;f<Math.log2(d.resolution/4);f++)el(g,'path',{d:`M${x+5} ${top-24+f*5}q9 5 5 12`,fill:'none','stroke-width':1.4});
        }
        el(s,'line',{x1:x0+barWidth,x2:x0+barWidth,y1:62,y2:110,stroke:'#283344'});
      }
    }
    let last=-2,lastRow=-1;
    function update(){const i=Math.floor((a.currentTime-d.origin)/d.step);if(i!==last){if(highlights[last])highlights[last].setAttribute('fill','transparent');if(highlights[i])highlights[i].setAttribute('fill','#dbeafe');const r=Math.floor(i/d.resolution/perRow);if(r!==lastRow&&rows[r]&&document.getElementById('follow').checked){score.scrollTop=rows[r].offsetTop-score.offsetTop;}lastRow=r;last=i;document.getElementById('position').textContent=i<0?'Before first bar':`Bar ${Math.floor(i/d.resolution)+1} · Beat ${Math.floor((i%d.resolution)/(d.resolution/4))+1}`;}}
    a.addEventListener('timeupdate',update);a.addEventListener('seeked',update);document.getElementById('speed').onchange=e=>a.playbackRate=Number(e.target.value);function tick(){if(!a.paused)update();requestAnimationFrame(tick);}tick();
    </script>'''
    components.html(html.replace('DATA',data).replace('AUDIO',base64.b64encode(audio).decode()),height=570)
