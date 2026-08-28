"""Lightweight, standalone HTTP web explorer for Meteo2Zarr datasets."""

import io
import json
import logging
import os
import re
import socket
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from meteo2zarr.core.store import MeteoZarr

logger = logging.getLogger("meteo2zarr.web")

HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Meteo2Zarr Visual Explorer</title>
  <style>
    :root {
      --bg-dark: #0f172a;
      --bg-panel: #1e293b;
      --bg-card: #334155;
      --border: #475569;
      --primary: #38bdf8;
      --primary-hover: #0284c7;
      --text: #f8fafc;
      --text-muted: #94a3b8;
      --accent: #10b981;
    }
    * { box-sizing: border-box; margin: 0; padding: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; }
    body { background: var(--bg-dark); color: var(--text); display: flex; height: 100vh; overflow: hidden; }
    
    /* Sidebar */
    #sidebar { width: 340px; background: var(--bg-panel); border-right: 1px solid var(--border); display: flex; flex-direction: column; flex-shrink: 0; }
    .side-header { padding: 14px 16px; border-bottom: 1px solid var(--border); }
    .brand { font-size: 1.1rem; font-weight: 700; color: var(--primary); display: flex; align-items: center; gap: 8px; }
    .store-name { font-size: 0.8rem; color: var(--text-muted); margin-top: 4px; word-break: break-all; }
    
    /* Tab Buttons */
    .tab-bar { display: flex; border-bottom: 1px solid var(--border); background: var(--bg-dark); }
    .tab-btn { flex: 1; padding: 10px; text-align: center; font-size: 0.8rem; font-weight: 600; cursor: pointer; color: var(--text-muted); border: none; background: transparent; transition: all 0.2s; }
    .tab-btn.active { color: var(--primary); background: var(--bg-panel); border-bottom: 2px solid var(--primary); }

    .side-controls { padding: 12px 16px; display: flex; flex-direction: column; gap: 10px; border-bottom: 1px solid var(--border); }
    label { font-size: 0.72rem; font-weight: 600; text-transform: uppercase; letter-spacing: 0.05em; color: var(--text-muted); display: block; margin-bottom: 3px; }
    select, input[type="text"] { width: 100%; background: var(--bg-dark); color: var(--text); border: 1px solid var(--border); padding: 7px 10px; border-radius: 6px; font-size: 0.82rem; outline: none; }
    select:focus, input[type="text"]:focus { border-color: var(--primary); }

    .vars-container { flex: 1; overflow-y: auto; padding: 8px 12px; }
    .var-card { padding: 7px 10px; border-radius: 6px; cursor: pointer; margin-bottom: 4px; transition: all 0.15s ease; border: 1px solid transparent; }
    .var-card:hover { background: var(--bg-card); }
    .var-card.active { background: #0369a1; border-color: var(--primary); }
    .var-title { font-size: 0.82rem; font-weight: 600; display: flex; justify-content: space-between; align-items: center; }
    .var-desc { font-size: 0.72rem; color: var(--text-muted); margin-top: 2px; }
    .var-badge { font-size: 0.68rem; background: var(--bg-dark); padding: 1px 5px; border-radius: 4px; border: 1px solid var(--border); }
    .var-card.active .var-badge { background: #0c4a6e; }

    /* Main Area */
    #main { flex: 1; display: flex; flex-direction: column; position: relative; background: #090d16; }
    .top-bar { height: 52px; background: var(--bg-panel); border-bottom: 1px solid var(--border); display: flex; align-items: center; justify-content: space-between; padding: 0 16px; gap: 12px; }
    .title-box { display: flex; align-items: center; gap: 8px; flex: 1; max-width: 450px; }
    .title-box input { padding: 6px 10px; font-size: 0.82rem; }
    
    .action-btn { background: var(--bg-card); color: var(--text); border: 1px solid var(--border); padding: 6px 12px; border-radius: 6px; font-size: 0.8rem; font-weight: 500; display: flex; align-items: center; gap: 6px; cursor: pointer; transition: all 0.15s; text-decoration: none; }
    .action-btn:hover { background: var(--primary-hover); color: white; border-color: var(--primary); }

    .view-panel { flex: 1; display: flex; flex-direction: column; overflow: hidden; position: relative; }
    .chart-container { flex: 1; display: flex; justify-content: center; align-items: center; position: relative; overflow: hidden; }
    #chart-img { max-width: 96%; max-height: 96%; object-fit: contain; border-radius: 8px; box-shadow: 0 10px 25px rgba(0,0,0,0.5); }
    .spinner { display: none; position: absolute; border: 4px solid rgba(255,255,255,0.1); border-left-color: var(--primary); border-radius: 50%; width: 40px; height: 40px; animation: spin 0.8s linear infinite; }
    @keyframes spin { to { transform: rotate(360deg); } }

    /* What / Summary View */
    #what-view { display: none; flex: 1; padding: 24px; overflow-y: auto; background: var(--bg-dark); }
    .what-header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 16px; }
    .what-code { background: var(--bg-panel); border: 1px solid var(--border); border-radius: 8px; padding: 20px; font-family: ui-monospace, "Cascadia Code", Consolas, monospace; font-size: 0.85rem; line-height: 1.5; color: #38bdf8; white-space: pre-wrap; word-break: break-word; }

    /* Time Slider Bar */
    .timeline-bar { height: 70px; background: var(--bg-panel); border-top: 1px solid var(--border); display: flex; align-items: center; padding: 0 20px; gap: 14px; }
    .player-btn { background: var(--bg-card); color: var(--text); border: 1px solid var(--border); width: 34px; height: 34px; border-radius: 6px; display: flex; align-items: center; justify-content: center; cursor: pointer; font-size: 0.95rem; transition: background 0.15s; }
    .player-btn:hover { background: var(--primary-hover); color: white; border-color: var(--primary); }
    .slider-wrap { flex: 1; display: flex; flex-direction: column; gap: 4px; }
    .slider-labels { display: flex; justify-content: space-between; font-size: 0.75rem; color: var(--text-muted); }
    input[type="range"] { width: 100%; accent-color: var(--primary); cursor: pointer; }
  </style>
</head>
<body>

  <!-- Sidebar -->
  <div id="sidebar">
    <div class="side-header">
      <div class="brand">☁️ Meteo2Zarr Explorer</div>
      <div class="store-name" id="store-title">Loading store...</div>
    </div>

    <!-- Navigation Tabs -->
    <div class="tab-bar">
      <button class="tab-btn active" id="tab-map-btn" onclick="switchTab('map')">🗺️ Map Viewer</button>
      <button class="tab-btn" id="tab-what-btn" onclick="switchTab('what')">📋 Store Summary (what)</button>
    </div>

    <!-- Controls (for Map View) -->
    <div id="map-controls">
      <div class="side-controls">
        <div>
          <label>Zarr Group</label>
          <select id="group-select" onchange="onGroupChange()"></select>
        </div>

        <div>
          <label>Colormap Palette</label>
          <select id="cmap-select" onchange="renderCurrentField()"></select>
        </div>

        <div>
          <label>Plot Method</label>
          <select id="method-select" onchange="renderCurrentField()">
            <option value="pcolormesh">pcolormesh (Default)</option>
            <option value="contourf">contourf (Filled Contours)</option>
            <option value="contour">contour (Line Contours)</option>
          </select>
        </div>

        <div>
          <label>Wind Overlay (Barbs / Vectors)</label>
          <select id="vector-select" onchange="renderCurrentField()">
            <option value="auto">Auto (Barbs for Wind fields)</option>
            <option value="barbs">Barbules (Wind Barbs)</option>
            <option value="quiver">Flèches (Wind Quiver)</option>
            <option value="streamplot">Lignes de courant (Streamlines)</option>
            <option value="none">Désactivé (No vectors)</option>
          </select>
        </div>

        <div>
          <label>Search Variable</label>
          <input type="text" id="var-search" placeholder="Filter variables..." oninput="filterVariables()">
        </div>
      </div>

      <div class="vars-container" id="vars-list"></div>
    </div>
  </div>

  <!-- Main View -->
  <div id="main">
    
    <!-- Top Action Bar -->
    <div class="top-bar">
      <div class="title-box">
        <label style="margin:0; white-space:nowrap;">Title:</label>
        <input type="text" id="custom-title" placeholder="Auto structured title" onchange="renderCurrentField()" onkeydown="if(event.key==='Enter') renderCurrentField()">
      </div>

      <div style="display: flex; gap: 8px; align-items: center;">
        <button class="action-btn" onclick="downloadExport('png')">💾 Download PNG</button>
        <button class="action-btn" onclick="downloadExport('pdf')">📄 Download PDF</button>
        <button class="player-btn" title="Refresh" onclick="renderCurrentField()">🔄</button>
      </div>
    </div>

    <!-- Map View Panel -->
    <div class="view-panel" id="map-view">
      <div class="chart-container">
        <div class="spinner" id="loading-spinner"></div>
        <img id="chart-img" alt="Map visualization">
      </div>

      <!-- Timeline Controls -->
      <div class="timeline-bar">
        <button class="player-btn" id="btn-prev" onclick="stepTime(-1)" title="Previous timestep">⏮</button>
        <button class="player-btn" id="btn-play" onclick="togglePlay()" title="Play / Pause animation">▶</button>
        <button class="player-btn" id="btn-next" onclick="stepTime(1)" title="Next timestep">⏭</button>

        <div class="slider-wrap">
          <div class="slider-labels">
            <span>Lead Time: <strong id="step-label" style="color:var(--primary);">+00h</strong></span>
            <span id="time-val-label">-</span>
          </div>
          <input type="range" id="time-slider" min="0" max="0" value="0" oninput="onTimeSliderChange()">
        </div>
      </div>
    </div>

    <!-- What Summary Panel -->
    <div id="what-view">
      <div class="what-header">
        <h2 style="font-size:1.1rem; color:var(--primary);">📋 Complete Store Inspection (`what`)</h2>
        <button class="action-btn" onclick="copyWhatText()">📋 Copy Summary</button>
      </div>
      <pre class="what-code" id="what-content">Loading store summary...</pre>
    </div>

  </div>

  <script>
    let storeInfo = null;
    let selectedGroup = null;
    let selectedField = null;
    let currentTimestep = 0;
    let isPlaying = false;
    let playTimer = null;
    let currentTab = 'map';
    let whatSummaryText = '';

    async function init() {
      try {
        const [infoRes, cmapsRes] = await Promise.all([
          fetch('/api/info').then(r => r.json()),
          fetch('/api/colormaps').then(r => r.json())
        ]);
        storeInfo = infoRes;
        document.getElementById('store-title').textContent = storeInfo.store_name;

        // Populate colormaps
        const cmapSel = document.getElementById('cmap-select');
        cmapsRes.colormaps.forEach(cm => {
          const opt = document.createElement('option');
          opt.value = cm;
          opt.textContent = cm;
          if (cm === 'Spectral_r') opt.selected = true;
          cmapSel.appendChild(opt);
        });

        // Populate groups
        const grpSel = document.getElementById('group-select');
        Object.keys(storeInfo.groups).forEach(g => {
          const opt = document.createElement('option');
          opt.value = g;
          opt.textContent = g + ' (' + storeInfo.groups[g].variables.length + ' vars)';
          grpSel.appendChild(opt);
        });

        if (Object.keys(storeInfo.groups).length > 0) {
          selectedGroup = Object.keys(storeInfo.groups)[0];
          onGroupChange();
        }
      } catch (err) {
        console.error('Initialization error:', err);
        alert('Failed to connect to Meteo2Zarr server.');
      }
    }

    function switchTab(tab) {
      currentTab = tab;
      document.getElementById('tab-map-btn').classList.toggle('active', tab === 'map');
      document.getElementById('tab-what-btn').classList.toggle('active', tab === 'what');

      document.getElementById('map-view').style.display = (tab === 'map') ? 'flex' : 'none';
      document.getElementById('map-controls').style.display = (tab === 'map') ? 'block' : 'none';
      document.getElementById('what-view').style.display = (tab === 'what') ? 'block' : 'none';

      if (tab === 'what' && !whatSummaryText) {
        loadWhatSummary();
      }
    }

    async function loadWhatSummary() {
      try {
        const res = await fetch('/api/what').then(r => r.json());
        whatSummaryText = res.summary || '';
        document.getElementById('what-content').textContent = whatSummaryText;
      } catch (err) {
        document.getElementById('what-content').textContent = 'Error loading store summary.';
      }
    }

    function copyWhatText() {
      if (whatSummaryText) {
        navigator.clipboard.writeText(whatSummaryText);
        alert('Summary copied to clipboard!');
      }
    }

    function onGroupChange() {
      selectedGroup = document.getElementById('group-select').value;
      const gData = storeInfo.groups[selectedGroup];
      
      const slider = document.getElementById('time-slider');
      const maxSteps = Math.max(0, (gData.timesteps ? gData.timesteps.length - 1 : 0));
      slider.max = maxSteps;
      slider.value = 0;
      currentTimestep = 0;
      updateTimeLabels();

      filterVariables();

      if (gData.variables.length > 0) {
        selectField(gData.variables[0].name);
      }
    }

    function filterVariables() {
      const q = document.getElementById('var-search').value.toLowerCase();
      const listEl = document.getElementById('vars-list');
      listEl.innerHTML = '';

      const gData = storeInfo.groups[selectedGroup];
      gData.variables.forEach(v => {
        if (!q || v.name.toLowerCase().includes(q) || (v.description && v.description.toLowerCase().includes(q))) {
          const card = document.createElement('div');
          card.className = 'var-card' + (v.name === selectedField ? ' active' : '');
          card.onclick = () => selectField(v.name);

          const badge = v.unit && v.unit !== 'unknown' ? v.unit : (v.level_type || '');
          card.innerHTML = `
            <div class="var-title">
              <span>${v.name}</span>
              ${badge ? `<span class="var-badge">${badge}</span>` : ''}
            </div>
            <div class="var-desc">${v.description || ''}</div>
          `;
          listEl.appendChild(card);
        }
      });
    }

    function selectField(fName) {
      selectedField = fName;
      document.querySelectorAll('.var-card').forEach(c => {
        c.classList.toggle('active', c.querySelector('.var-title span').textContent === fName);
      });
      renderCurrentField();
    }

    function getRenderUrl(format = 'png') {
      if (!selectedGroup || !selectedField) return '';
      const cmap = document.getElementById('cmap-select').value;
      const method = document.getElementById('method-select').value;
      const title = document.getElementById('custom-title').value.trim();

      const vectors = document.getElementById('vector-select') ? document.getElementById('vector-select').value : 'auto';
      let url = `/api/render?group=${encodeURIComponent(selectedGroup)}&field=${encodeURIComponent(selectedField)}&timestep=${currentTimestep}&cmap=${encodeURIComponent(cmap)}&method=${encodeURIComponent(method)}&vectors=${encodeURIComponent(vectors)}&format=${format}`;
      if (title) url += `&title=${encodeURIComponent(title)}`;
      return url;
    }

    function renderCurrentField() {
      if (currentTab !== 'map' || !selectedGroup || !selectedField) return;

      const spinner = document.getElementById('loading-spinner');
      const img = document.getElementById('chart-img');

      spinner.style.display = 'block';
      const url = getRenderUrl('png') + `&t=${Date.now()}`;

      const tempImg = new Image();
      tempImg.onload = () => {
        img.src = tempImg.src;
        spinner.style.display = 'none';
      };
      tempImg.onerror = () => {
        spinner.style.display = 'none';
      };
      tempImg.src = url;
    }

    function downloadExport(format) {
      const url = getRenderUrl(format);
      if (url) {
        window.open(url, '_blank');
      }
    }

    function onTimeSliderChange() {
      currentTimestep = parseInt(document.getElementById('time-slider').value, 10);
      updateTimeLabels();
      renderCurrentField();
    }

    function stepTime(delta) {
      const slider = document.getElementById('time-slider');
      const maxVal = parseInt(slider.max, 10);
      let nextVal = currentTimestep + delta;
      if (nextVal > maxVal) nextVal = 0;
      if (nextVal < 0) nextVal = maxVal;
      slider.value = nextVal;
      onTimeSliderChange();
    }

    function togglePlay() {
      isPlaying = !isPlaying;
      document.getElementById('btn-play').textContent = isPlaying ? '⏸' : '▶';
      if (isPlaying) {
        playTimer = setInterval(() => stepTime(1), 1200);
      } else {
        clearInterval(playTimer);
      }
    }

    function updateTimeLabels() {
      const gData = storeInfo.groups[selectedGroup];
      if (gData && gData.timesteps && gData.timesteps.length > currentTimestep) {
        document.getElementById('step-label').textContent = `+${currentTimestep.toString().padStart(2, '0')}h`;
        document.getElementById('time-val-label').textContent = gData.timesteps[currentTimestep];
      } else {
        document.getElementById('step-label').textContent = `Step ${currentTimestep}`;
        document.getElementById('time-val-label').textContent = '';
      }
    }

    window.onload = init;
  </script>
</body>
</html>
"""


class ZarrExplorerHandler(BaseHTTPRequestHandler):
    """HTTP Request Handler providing REST endpoints and Single-Page Application."""

    store: Optional[MeteoZarr] = None

    def log_message(self, format: str, *args: Any) -> None:
        """Silence standard request logging unless debug is enabled."""
        logger.debug("%s - %s", self.address_string(), format % args)

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        params = urllib.parse.parse_qs(parsed.query)

        if path == "/":
            self.send_response(200)
            self.send_header("Content-type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(HTML_TEMPLATE.encode("utf-8"))
            return

        if path == "/api/colormaps":
            cmaps = sorted([
                "Spectral_r", "turbo", "viridis", "coolwarm", "RdYlBu_r", "plasma",
                "inferno", "magma", "cividis", "Blues", "Reds", "YlOrRd", "PuBuGn",
                "jet", "terrain", "ocean", "seismic", "BrBG", "twilight"
            ] + [c for c in plt.colormaps() if not c.endswith("_r") and c not in ["Spectral", "RdYlBu"]])
            unique_cmaps = sorted(list(set(cmaps)))
            self._send_json({"colormaps": unique_cmaps})
            return

        if path == "/api/what":
            if not self.store:
                self._send_json({"error": "Store not loaded"}, status=500)
                return

            summary_text = self.store.what(stdout=False)
            self._send_json({
                "store_name": self.store.path.name,
                "summary": summary_text,
            })
            return

        if path == "/api/info":
            if not self.store:
                self._send_json({"error": "Store not loaded"}, status=500)
                return

            groups_info = {}
            for gname, gds in self.store.groups.items():
                vars_list = []
                for vname, da in gds.data_vars.items():
                    vars_list.append({
                        "name": vname,
                        "unit": da.attrs.get("units", da.attrs.get("unit", "")),
                        "description": da.attrs.get("long_name", da.attrs.get("description", "")),
                        "level_type": da.attrs.get("level_type", ""),
                        "level_value": da.attrs.get("level_value", 0),
                        "height_above_ground": da.attrs.get("height_above_ground", None),
                    })

                t_steps = []
                time_dim = "time" if "time" in gds.dims else ("valid_time" if "valid_time" in gds.dims else None)
                if time_dim and time_dim in gds.coords:
                    t_steps = [str(t)[:19] for t in gds.coords[time_dim].values]

                groups_info[gname] = {
                    "variables": vars_list,
                    "timesteps": t_steps,
                }

            self._send_json({
                "store_name": self.store.path.name,
                "groups": groups_info,
            })
            return

        if path == "/api/render":
            group = params.get("group", [None])[0]
            field = params.get("field", [None])[0]
            timestep_str = params.get("timestep", ["0"])[0]
            cmap = params.get("cmap", ["Spectral_r"])[0]
            method = params.get("method", ["pcolormesh"])[0]
            title = params.get("title", [None])[0]
            fmt = params.get("format", ["png"])[0].lower()
            vectors = params.get("vectors", ["auto"])[0]

            overlay_vectors = False
            vec_method = "barbs"
            if vectors == "auto":
                overlay_vectors = "wdir" in (field or "").lower() or "wind" in (field or "").lower()
            elif vectors in ("barbs", "quiver", "streamplot"):
                overlay_vectors = True
                vec_method = vectors
            elif vectors == "none":
                overlay_vectors = False

            if fmt not in ("png", "pdf"):
                fmt = "png"

            try:
                timestep = int(timestep_str)
            except ValueError:
                timestep = 0

            if not field or not self.store:
                self.send_error(400, "Missing required field parameter")
                return

            try:
                buf = io.BytesIO()
                fig, ax = self.store.plot(
                    field=field,
                    group=group,
                    timestep=timestep,
                    colormap=cmap,
                    plot_method=method,
                    title=title,
                    vector_plot_method=vec_method,
                    overlay_vectors=overlay_vectors,
                    savefig=buf,
                    format=fmt,
                    figsize=(11, 8),
                    dpi=130,
                )
                plt.close(fig)
                buf.seek(0)
                data_bytes = buf.getvalue()

                content_type = "application/pdf" if fmt == "pdf" else "image/png"
                filename = f"{field}_{group or 'store'}_step{timestep}.{fmt}"

                self.send_response(200)
                self.send_header("Content-type", content_type)
                self.send_header("Content-Length", str(len(data_bytes)))
                if fmt == "pdf":
                    self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
                self.end_headers()
                self.wfile.write(data_bytes)
                return
            except Exception as e:
                logger.exception("Render failed: %s", e)
                self.send_error(500, f"Render failed: {e}")
                return

        self.send_error(404, "Not found")

    def _send_json(self, data: Dict[str, Any], status: int = 200) -> None:
        payload = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def launch_explorer(
    store_path: str | Path,
    host: str = "0.0.0.0",
    port: int = 8080,
    open_browser: bool = False,
) -> None:
    """Start threaded Web Explorer HTTP server."""
    p = Path(store_path)
    if not p.exists():
        print(f"[ERROR] Store path does not exist: {p}")
        return

    print(f"Loading Zarr store: {p}...")
    store = MeteoZarr(p)

    ZarrExplorerHandler.store = store
    server = ThreadingHTTPServer((host, port), ZarrExplorerHandler)

    display_host = "localhost" if host in ("0.0.0.0", "127.0.0.1") else host
    print("=" * 65)
    print("☁️  METEO2ZARR VISUAL EXPLORER")
    print("=" * 65)
    print(f"Store Path  : {p.resolve()}")
    print(f"Server URL  : http://{display_host}:{port}")
    print(f"Remote IP   : http://{host}:{port}")
    print("=" * 65)
    print("Press Ctrl+C to stop server.\n")

    if open_browser:
        try:
            webbrowser.open(f"http://localhost:{port}")
        except Exception:
            pass

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping Meteo2Zarr Explorer server...")
        server.server_close()
