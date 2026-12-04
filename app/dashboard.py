from fastapi.responses import HTMLResponse


def dashboard_page():

    return HTMLResponse(
        content=HTML,
        headers={"Cache-Control": "no-store"}
    )


HTML = r"""
<!DOCTYPE html>
<html lang="uk">
<head>
<meta charset="UTF-8">
<meta name="viewport"
      content="width=device-width, initial-scale=1">
<meta name="theme-color" content="#10141c">

<title>Inverter Monitor</title>

<style>

* {
    box-sizing: border-box;
}

body {
    margin: 0;
    background: #10141c;
    color: #e5e7eb;
    font-family: Arial, sans-serif;
}

main {
    max-width: 540px;
    margin: auto;
    padding: 16px;
}

h1 {
    font-size: 22px;
    margin: 0;
}

h2 {
    font-size: 17px;
    margin: 0 0 14px;
}

.header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    margin-bottom: 16px;
}

.status {
    color: #9ca3af;
    font-size: 13px;
}

.panel {
    background: #1a202c;
    border: 1px solid #303846;
    border-radius: 16px;
    padding: 16px;
    margin-bottom: 14px;
}

.flow {
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 8px;
    align-items: center;
}

.node {
    border: 1px solid currentColor;
    border-radius: 12px;
    padding: 14px 4px;
    text-align: center;
}

.solar {
    color: #e8c45b;
    grid-column: 2;
}

.grid {
    color: #75a9ed;
    grid-column: 1;
}

.inverter {
    color: #b9c0cd;
    grid-column: 2;
}

.house {
    color: #b6a0ec;
    grid-column: 3;
}

.battery {
    color: #78b99b;
    grid-column: 2;
}

.symbol {
    font-size: 25px;
    margin-bottom: 8px;
}

.value {
    font-size: clamp(16px, 4.5vw, 23px);
    font-weight: bold;
    margin: 6px 0;
    white-space: nowrap;
}

.label {
    font-size: 12px;
}

.arrow {
    text-align: center;
    color: #8290a3;
    grid-column: 2;
    font-size: 20px;
}

.details {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 14px;
}

.detail-label {
    font-size: 12px;
    color: #9ca3af;
    margin-bottom: 5px;
}

.detail-value {
    font-size: 19px;
}

table {
    width: 100%;
    border-collapse: collapse;
    font-size: 13px;
}

th, td {
    padding: 12px 3px;
    border-bottom: 1px solid #303846;
    text-align: right;
    font-variant-numeric: tabular-nums;
}

th:first-child, td:first-child {
    text-align: left;
}

th {
    color: #9ca3af;
    font-weight: normal;
}

.note {
    color: #9ca3af;
    font-size: 12px;
    line-height: 1.6;
}


.energy-controls [hidden] {display:none!important}
.energy-controls {display:flex;flex-wrap:wrap;gap:8px;margin:10px 0}
.energy-controls button,.energy-controls input {background:#10141c;color:#e5e7eb;border:1px solid #465164;border-radius:8px;padding:9px;font:inherit;min-width:0;color-scheme:dark}
.energy-controls button[aria-pressed="true"] {border-color:#75a9ed;background:#26364c}
.chart-scroll {overflow-x:auto;overscroll-behavior-x:contain}
#energy-chart {display:block;height:245px;width:100%}
.energy-legend {display:flex;flex-wrap:wrap;gap:8px;font-size:12px;margin:10px 0}
.energy-legend label {display:flex;align-items:center;gap:4px}
</style>
</head>

<body>
<main>

<div class="header">
    <h1>Inverter Monitor</h1>
    <span class="status" id="status">
        Підключення...
    </span>
</div>

<div class="panel">

<div class="flow">

    <div class="node solar">
        <div class="symbol">☀</div>
        <div class="value" id="solar">—</div>
        <div class="label">Сонце</div>
    </div>

    <div class="arrow" id="solar-arrow">↓</div>

    <div class="node grid">
        <div class="symbol">ϟ</div>
        <div class="value" id="grid">—</div>
        <div class="label">Мережа</div>
    </div>

    <div class="node inverter">
        <div class="symbol">▣</div>
        <div class="label">Інвертор</div>
        <div class="label" id="mode">—</div>
    </div>

    <div class="node house">
        <div class="symbol">⌂</div>
        <div class="value" id="load">—</div>
        <div class="label">Будинок</div>
    </div>

    <div class="arrow" id="battery-arrow">↕</div>

    <div class="node battery" id="battery-box">
        <div class="symbol">▰</div>
        <div class="value" id="battery-voltage">—</div>
        <div class="label" id="battery-power">—</div>
    </div>

</div>

</div>

<div class="panel">
<h2>Поточні параметри</h2>

<div class="details">

    <div>
        <div class="detail-label">Напруга мережі</div>
        <div class="detail-value" id="grid-voltage">—</div>
    </div>

    <div>
        <div class="detail-label">Струм АКБ</div>
        <div class="detail-value" id="battery-current">—</div>
    </div>

    <div>
        <div class="detail-label">Напруга сонячних панелей</div>
        <div class="detail-value" id="solar-voltage">—</div>
    </div>

    <div>
        <div class="detail-label">Температура інвертора</div>
        <div class="detail-value" id="temperature">—</div>
    </div>

    <div>
        <div class="detail-label">Навантаження</div>
        <div class="detail-value" id="load-percent">—</div>
    </div>

    <div>
        <div class="detail-label">Вихідна напруга</div>
        <div class="detail-value" id="output-voltage">—</div>
    </div>

</div>
</div>

<div class="panel">

<h2>Енергетична статистика</h2>
<div class="energy-controls">
<button id="daily-btn" aria-pressed="true">Доба</button>
<button id="monthly-btn" aria-pressed="false">Місяць</button>
<input id="energy-date" type="date" aria-label="Дата">
<input id="energy-month" type="month" aria-label="Місяць" hidden>
</div>
<p class="note" id="energy-status" role="status">Завантаження...</p>
<div class="energy-legend" id="energy-legend"></div>
<div class="chart-scroll"><canvas id="energy-chart" aria-label="Графік енергопотоків у кВт·год"></canvas></div>
<p class="note" id="chart-detail">Натисни на графік для перегляду точки. Сірі смуги — неповне покриття; порожні ділянки — немає даних або майбутній час.</p>
<div class="energy-controls" id="period-buttons">
<button data-period="total" aria-pressed="true">Загалом</button>
<button data-period="day" aria-pressed="false">День</button>
<button data-period="night" aria-pressed="false">Ніч</button>
</div>
<table><thead><tr><th>Енергопотік</th><th>кВт·год</th></tr></thead><tbody id="statistics"></tbody></table>
<p class="note" id="coverage">Завантаження...</p>
<h2>Баланс системи</h2>
<table><thead><tr><th>кВт·год</th><th>День</th><th>Ніч</th><th>Разом</th></tr></thead><tbody id="system-balance"></tbody></table>
<p class="note">Залишок = надходження мінус витрати на спільному покритті всіх потоків. Це не підтверджені втрати інвертора. Енергія розрахована з виміряної потужності; експорт ще не перевірено фізично.</p>
</div>

<div class="panel note">
    Останні дані: <span id="updated">—</span>
    <br>
    Оновлення показників кожні 10 секунд.
    <br>
    Статистика оновлюється щохвилини.
</div>

</main>

<script>

function put(id, value) {
    document.getElementById(id).textContent = value;
}

function number(value, digits = 1) {
    if (value === null || value === undefined) {
        return "—";
    }

    if (!Number.isFinite(Number(value))) {
        return "—";
    }

    return Number(value).toLocaleString("uk-UA", {
        minimumFractionDigits: digits,
        maximumFractionDigits: digits
    });
}

function power(value) {

    if (value === null || value === undefined) {
        return "—";
    }

    if (Math.abs(value) >= 1000) {
        return number(value / 1000, 2) + " кВт";
    }

    return number(value, 0) + " Вт";
}

function setStatus(text, color) {
    put("status", text);
    document.getElementById("status").style.color = color;
}

async function updateLive() {

    try {

        const response = await fetch(
            "/api/temporary/live",
            {cache: "no-store"}
        );

        if (!response.ok) {
            throw new Error("HTTP error");
        }

        const data = await response.json();

        if (!data || !data.timestamp) {
            throw new Error("No data");
        }

        put("solar", power(data.solar_power));
        put("grid", power(data.grid_power));
        put("load", power(data.load_power));

        put(
            "battery-voltage",
            number(data.battery_voltage) + " В"
        );

        const bp = data.battery_power;

        if (bp > 0) {
            put("battery-power", "Заряд " + power(bp));
            put("battery-arrow", "↓");
        } else if (bp < 0) {
            put("battery-power", "Розряд " + power(-bp));
            put("battery-arrow", "↑");
        } else {
            put("battery-power", power(bp));
            put("battery-arrow", "↕");
        }

        put(
            "solar-arrow",
            data.solar_power > 0 ? "↓" : "·"
        );

        const modes = {
            "Off-Grid Mode": "Автономний",
            "Mains Mode": "Мережевий",
            "Bypass Mode": "Байпас",
            "Standby Mode": "Очікування",
            "Charging Mode": "Заряджання",
            "Fault Mode": "Помилка"
        };

        put(
            "mode",
            modes[data.operating_mode]
            || data.operating_mode
            || "—"
        );

        put("grid-voltage",
            number(data.grid_voltage) + " В");

        put("battery-current",
            number(data.battery_current) + " А");

        put("solar-voltage",
            number(data.solar_voltage) + " В");

        put("temperature",
            number(data.inverter_temperature, 0) + " °C");

        put("load-percent",
            number(data.load_percent, 0) + " %");

        put("output-voltage",
            number(data.output_voltage) + " В");

        const stamp = new Date(data.timestamp);

        put(
            "updated",
            stamp.toLocaleString("uk-UA", {
                timeZone: "Europe/Kyiv"
            })
        );

        const age = (Date.now() - stamp.getTime()) / 1000;

        if (Number.isFinite(age) && age <= 35) {
            setStatus("● Online", "#78b99b");
        } else {
            setStatus("● Дані застарілі", "#e8c45b");
        }

    } catch (error) {
        setStatus("● Немає зв'язку", "#e58a8a");
    }
}

const energyFields = [
 ["Сонце","solar_kwh","#e8c45b"],
 ["Будинок","load_kwh","#b6a0ec"],
 ["Імпорт мережі","grid_import_kwh","#75a9ed"],
 ["Експорт мережі","grid_export_kwh","#507bb1"],
 ["Заряд АКБ","battery_charge_kwh","#78b99b"],
 ["Розряд АКБ","battery_discharge_kwh","#e58a8a"]
];
let energyMode="daily", energyPeriod="total", energyData=null, requestId=0;
const dateInput=document.getElementById("energy-date");
const monthInput=document.getElementById("energy-month");
const canvas=document.getElementById("energy-chart");
const visible=new Set(energyFields.map(f=>f[1]));
function kyivDate(){
 const parts=new Intl.DateTimeFormat("en-CA",{timeZone:"Europe/Kyiv",year:"numeric",month:"2-digit",day:"2-digit"}).formatToParts(new Date());
 const get=t=>parts.find(p=>p.type===t).value;
 return get("year")+"-"+get("month")+"-"+get("day");
}
dateInput.value=kyivDate(); monthInput.value=dateInput.value.slice(0,7);
function metric(p,k){
 const m=p && p.metrics && p.metrics[k];
 if(!m || (m.quality && m.quality.covered_seconds===0)) return null;
 const v=typeof m==="number"?m:(m.value ?? m.value_kwh ?? m.kwh ?? m.energy_kwh);
 return typeof v==="number" && Number.isFinite(v)?v:null;
}
function signed(v){return typeof v==="number" && v>0?"+"+number(v,3):number(v,3);}
function addRow(body,values){const tr=document.createElement("tr");for(const v of values){const td=document.createElement("td");td.textContent=v;tr.appendChild(td);}body.appendChild(tr);}
function renderSummary(){
 const body=document.getElementById("statistics"), bal=document.getElementById("system-balance");
 body.replaceChildren();bal.replaceChildren();if(!energyData)return;
 const p=energyData.summary[energyPeriod];
 for(const [label,key] of energyFields)addRow(body,[label,signed(metric(p,key))]);
 addRow(body,["Баланс АКБ",signed(p.balance.battery_delta_kwh)]);
 put("coverage","Покриття спільними даними: "+number(p.quality.coverage_percent,1)+"%; вимірювань: "+p.samples);
 for(const [label,key] of [["Надходження","total_input_kwh"],["Витрати","total_output_kwh"],["Залишок","system_residual_kwh"]]){
 addRow(bal,[label,...["day","night","total"].map(k=>signed(energyData.summary[k].balance[key]))]);
 }
}
for(const [label,key,color] of energyFields){const l=document.createElement("label"),c=document.createElement("input");c.type="checkbox";c.checked=true;c.addEventListener("change",()=>{if(c.checked)visible.add(key);else visible.delete(key);drawChart();});l.append(c,document.createTextNode(label));l.style.color=color;document.getElementById("energy-legend").appendChild(l);}
let chartGeometry=null;
function drawChart(){
 const points=energyData?energyData.points:[];
 const width=Math.max(canvas.parentElement.clientWidth,points.length*(energyMode==="daily"?4:14)+55),height=245;
 canvas.style.width=width+"px";const dpr=Math.min(window.devicePixelRatio||1,2);canvas.width=width*dpr;canvas.height=height*dpr;
 const ctx=canvas.getContext("2d");ctx.scale(dpr,dpr);ctx.font="11px Arial";
 const left=48,right=8,top=15,bottom=30,w=width-left-right,h=height-top-bottom;
 let lo=0,hi=0;for(const p of points)for(const [,key] of energyFields){if(!visible.has(key))continue;const v=metric(p.total,key);if(v!==null){lo=Math.min(lo,v);hi=Math.max(hi,v);}}
 if(lo===hi)hi=1;const y=v=>top+(hi-v)/(hi-lo)*h;
 const step=w/Math.max(1,points.length);chartGeometry={left,step,points};
 for(let i=0;i<points.length;i++){const p=points[i],q=p.total.quality;if(!p.future && q && q.status!=="complete"){ctx.fillStyle="rgba(156,163,175,0.10)";ctx.fillRect(left+i*step,top,step,h);}}
 ctx.strokeStyle="#465164";ctx.fillStyle="#b9c0cd";ctx.textAlign="right";
 for(let j=0;j<=4;j++){const v=lo+(hi-lo)*j/4,yy=y(v);ctx.beginPath();ctx.moveTo(left,yy);ctx.lineTo(width-right,yy);ctx.stroke();ctx.fillText(number(v,3),left-4,yy+4);}
 ctx.strokeStyle="#b9c0cd";ctx.beginPath();ctx.moveTo(left,y(0));ctx.lineTo(width-right,y(0));ctx.stroke();
 for(const [,key,color] of energyFields){if(!visible.has(key))continue;ctx.strokeStyle=color;ctx.fillStyle=color;ctx.lineWidth=1.4;ctx.beginPath();let active=false;for(let i=0;i<points.length;i++){const v=metric(points[i].total,key),x=left+(i+.5)*step;if(v===null||points[i].future){active=false;continue;}if(active)ctx.lineTo(x,y(v));else ctx.moveTo(x,y(v));active=true;}ctx.stroke();for(let i=0;i<points.length;i++){const v=metric(points[i].total,key);if(v!==null&&!points[i].future)ctx.fillRect(left+(i+.5)*step-1,y(v)-1,2,2);}}
 ctx.fillStyle="#b9c0cd";ctx.textAlign="center";const every=energyMode==="daily"?24:Math.max(1,Math.ceil(points.length/7));for(let i=0;i<points.length;i+=every)ctx.fillText(points[i].label,left+(i+.5)*step,height-9);
}
canvas.addEventListener("click",e=>{if(!chartGeometry)return;const {left,step,points}=chartGeometry;const p=points[Math.floor((e.clientX-canvas.getBoundingClientRect().left-left)/step)];if(!p)return;put("chart-detail",p.label+": "+energyFields.map(([l,k])=>l+" "+signed(metric(p.total,k))).join(" · ")+" кВт·год");});
window.addEventListener("resize",drawChart);
function setEnergyMode(mode){energyMode=mode;dateInput.hidden=mode!=="daily";monthInput.hidden=mode!=="monthly";document.getElementById("daily-btn").setAttribute("aria-pressed",String(mode==="daily"));document.getElementById("monthly-btn").setAttribute("aria-pressed",String(mode==="monthly"));energyData=null;renderSummary();drawChart();updateStatistics();}
document.getElementById("daily-btn").onclick=()=>setEnergyMode("daily");document.getElementById("monthly-btn").onclick=()=>setEnergyMode("monthly");dateInput.onchange=()=>setEnergyMode("daily");monthInput.onchange=()=>setEnergyMode("monthly");
for(const b of document.querySelectorAll("[data-period]"))b.onclick=()=>{energyPeriod=b.dataset.period;for(const x of document.querySelectorAll("[data-period]"))x.setAttribute("aria-pressed",String(x===b));renderSummary();};
async function updateStatistics(){
 const id=++requestId;const mode=energyMode;let query;
 if(mode==="daily")query="date="+encodeURIComponent(dateInput.value);else{const [year,month]=monthInput.value.split("-");query="year="+encodeURIComponent(year)+"&month="+encodeURIComponent(month);}
 put("energy-status","Оновлення статистики...");
 try{const response=await fetch("/api/temporary/energy/"+mode+"?"+query,{cache:"no-store"});if(!response.ok)throw Error("HTTP "+response.status);const data=await response.json();if(id!==requestId)return;if(!Array.isArray(data.points)||!data.summary)throw Error("Invalid data");energyData=data;renderSummary();drawChart();put("energy-status","Дані агрегатів · кВт·год за "+(mode==="daily"?"5 хвилин":"добу"));}catch(e){if(id===requestId)put("energy-status","Статистика недоступна або застаріла.");}
}

async function liveLoop() {
    await updateLive();
    setTimeout(liveLoop, 10000);
}

async function statisticsLoop() {
    await updateStatistics();
    setTimeout(statisticsLoop, 60000);
}

liveLoop();
statisticsLoop();

</script>

</body>
</html>
"""
