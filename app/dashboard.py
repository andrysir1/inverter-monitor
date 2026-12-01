from fastapi.responses import HTMLResponse


def dashboard_page():

    return HTMLResponse(
        content=HTML,
        headers={"Cache-Control": "no-store"}
    )


HTML = """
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

<h2>Статистика за сьогодні</h2>

<table>
<thead>
<tr>
    <th>кВт·год</th>
    <th>День</th>
    <th>Ніч</th>
    <th>Разом</th>
</tr>
</thead>
<tbody id="statistics"></tbody>
</table>

<p class="note" id="coverage">Завантаження...</p>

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

async function updateStatistics() {

    try {

        const response = await fetch(
            "/api/temporary/statistics",
            {cache: "no-store"}
        );

        if (!response.ok) {
            throw new Error("HTTP error");
        }

        const data = await response.json();

        const fields = [
            ["Сонце", "solar_kwh"],
            ["Будинок", "load_kwh"],
            ["Мережа", "grid_kwh"],
            ["Заряд АКБ", "battery_charge_kwh"],
            ["Розряд АКБ", "battery_discharge_kwh"],
            ["Баланс АКБ", "battery_delta_kwh"]
        ];

        const tbody = document.getElementById(
            "statistics"
        );

        tbody.replaceChildren();

        for (const [label, key] of fields) {

            const row = document.createElement("tr");

            const values = [
                label,
                number(data.day[key], 3),
                number(data.night[key], 3),
                number(data.total[key], 3)
            ];

            for (const value of values) {
                const cell = document.createElement("td");
                cell.textContent = value;
                row.appendChild(cell);
            }

            tbody.appendChild(row);
        }

        put(
            "coverage",
            "Покриття даними: "
            + number(data.coverage_percent, 1)
            + "%. Вимірювань: "
            + data.samples
            + "."
        );

    } catch (error) {
        put("coverage", "Статистика недоступна або застаріла.");
    }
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
