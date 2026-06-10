"""
Generates a self-contained HTML dashboard for a completed Whisper Market game.
No server needed — open the output file directly in a browser.
Requires internet access to load vis-network from CDN.
"""

import json
import os


def generate_dashboard(game_result, output_path: str) -> None:
    """
    Write a self-contained HTML file visualising the game result.

    game_result can be a GameResult dataclass or a plain dict with the same fields.
    """
    if hasattr(game_result, "__dataclass_fields__"):
        from dataclasses import asdict
        data = asdict(game_result)
    else:
        data = dict(game_result)

    # Secret is shown post-game for analysis
    game_json = json.dumps(data, indent=2, default=str)

    html = _build_html(game_json, data)

    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(html)


def _build_html(game_json: str, data: dict) -> str:
    num_rounds = data.get("total_rounds", 0)
    game_id = data.get("game_id", "unknown")
    winner = data.get("winner") or "No winner"
    secret = data.get("secret", "")
    budget = data.get("budget_spent", 0.0)

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1.0"/>
<title>Whisper Market — {game_id}</title>
<!-- vis-network requires internet access -->
<script src="https://unpkg.com/vis-network@9.1.9/standalone/umd/vis-network.min.js"></script>
<style>
  :root {{
    --bg: #0f1117;
    --surface: #1a1d27;
    --border: #2a2d3a;
    --accent: #6c63ff;
    --green: #4caf72;
    --red: #e05c5c;
    --yellow: #f0c060;
    --text: #e0e0e8;
    --muted: #7a7d90;
  }}
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    background: var(--bg);
    color: var(--text);
    font-family: 'Segoe UI', system-ui, sans-serif;
    font-size: 13px;
    height: 100vh;
    display: flex;
    flex-direction: column;
    overflow: hidden;
  }}
  /* ---- header ---- */
  #header {{
    background: var(--surface);
    border-bottom: 1px solid var(--border);
    padding: 10px 18px;
    display: flex;
    align-items: center;
    gap: 24px;
    flex-shrink: 0;
  }}
  #header h1 {{ font-size: 18px; color: var(--accent); letter-spacing: 1px; }}
  .badge {{
    background: var(--border);
    border-radius: 4px;
    padding: 3px 8px;
    font-size: 11px;
    color: var(--muted);
  }}
  .badge span {{ color: var(--text); }}
  /* ---- controls bar ---- */
  #controls {{
    background: var(--surface);
    border-bottom: 1px solid var(--border);
    padding: 8px 18px;
    display: flex;
    align-items: center;
    gap: 14px;
    flex-shrink: 0;
  }}
  #controls label {{ color: var(--muted); font-size: 11px; white-space: nowrap; }}
  #round-slider {{
    -webkit-appearance: none;
    width: 260px;
    height: 4px;
    background: var(--border);
    border-radius: 2px;
    outline: none;
  }}
  #round-slider::-webkit-slider-thumb {{
    -webkit-appearance: none;
    width: 14px; height: 14px;
    border-radius: 50%;
    background: var(--accent);
    cursor: pointer;
  }}
  #round-label {{
    color: var(--accent);
    font-weight: 600;
    min-width: 60px;
  }}
  /* budget bar */
  #budget-outer {{
    flex: 1;
    height: 6px;
    background: var(--border);
    border-radius: 3px;
    overflow: hidden;
    max-width: 200px;
  }}
  #budget-fill {{
    height: 100%;
    background: linear-gradient(90deg, var(--green), var(--yellow));
    border-radius: 3px;
    transition: width 0.3s;
  }}
  #budget-text {{ color: var(--muted); font-size: 11px; white-space: nowrap; }}
  /* ---- main layout ---- */
  #main {{
    display: flex;
    flex: 1;
    overflow: hidden;
    gap: 0;
  }}
  /* left panel: scores */
  #scores-panel {{
    width: 200px;
    border-right: 1px solid var(--border);
    overflow-y: auto;
    padding: 12px;
    flex-shrink: 0;
  }}
  #scores-panel h2 {{ font-size: 11px; color: var(--muted); text-transform: uppercase; letter-spacing: 1px; margin-bottom: 10px; }}
  .agent-score {{
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 8px 10px;
    margin-bottom: 6px;
    transition: border-color 0.2s;
  }}
  .agent-score.winner {{ border-color: var(--yellow); }}
  .agent-name {{ font-weight: 600; font-size: 12px; margin-bottom: 4px; }}
  .score-bar-outer {{ height: 4px; background: var(--border); border-radius: 2px; overflow: hidden; margin-bottom: 4px; }}
  .score-bar-fill {{ height: 100%; background: var(--accent); border-radius: 2px; transition: width 0.4s; }}
  .score-val {{ font-size: 11px; color: var(--muted); }}
  .rep-val {{ font-size: 10px; margin-top: 3px; }}
  /* center panel: network */
  #network-wrap {{
    flex: 1;
    position: relative;
    overflow: hidden;
  }}
  #network {{
    width: 100%;
    height: 100%;
  }}
  #net-legend {{
    position: absolute;
    bottom: 10px;
    left: 10px;
    background: rgba(26,29,39,0.9);
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 8px 12px;
    font-size: 11px;
    color: var(--muted);
    line-height: 1.8;
  }}
  .legend-dot {{ display: inline-block; width: 10px; height: 10px; border-radius: 50%; margin-right: 5px; }}
  .legend-line {{ display: inline-block; width: 20px; height: 3px; border-radius: 2px; margin-right: 5px; vertical-align: middle; }}
  /* right panel: trade log */
  #trade-panel {{
    width: 260px;
    border-left: 1px solid var(--border);
    overflow-y: auto;
    padding: 12px;
    flex-shrink: 0;
  }}
  #trade-panel h2 {{ font-size: 11px; color: var(--muted); text-transform: uppercase; letter-spacing: 1px; margin-bottom: 10px; }}
  .trade-item {{
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 5px;
    padding: 7px 9px;
    margin-bottom: 5px;
    font-size: 11px;
  }}
  .trade-kept {{ border-left: 3px solid var(--green); }}
  .trade-broken {{ border-left: 3px solid var(--red); }}
  .trade-header {{ display: flex; justify-content: space-between; font-weight: 600; margin-bottom: 3px; }}
  .trade-frags {{ color: var(--accent); font-family: monospace; }}
  .trade-promise {{ color: var(--muted); font-style: italic; margin-top: 3px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
  .verdict-ok {{ color: var(--green); }}
  .verdict-bad {{ color: var(--red); }}
  /* secret reveal */
  #secret-reveal {{
    font-size: 11px;
    color: var(--muted);
    padding: 0 18px;
    margin-left: auto;
    font-family: monospace;
  }}
  #secret-reveal span {{ color: var(--yellow); letter-spacing: 2px; }}
</style>
</head>
<body>

<div id="header">
  <h1>⬡ WHISPER MARKET</h1>
  <div class="badge">Game <span>{game_id}</span></div>
  <div class="badge">Rounds <span>{num_rounds}</span></div>
  <div class="badge">Winner <span>{winner}</span></div>
  <div id="secret-reveal">Secret: <span id="secret-chars">{'·' * len(secret)}</span></div>
</div>

<div id="controls">
  <label>Round:</label>
  <input type="range" id="round-slider" min="1" max="{max(num_rounds,1)}" value="1" step="1"/>
  <span id="round-label">1 / {num_rounds}</span>
  <div style="flex:1"></div>
  <span id="budget-text">Budget: $0</span>
  <div id="budget-outer"><div id="budget-fill" style="width:0%"></div></div>
</div>

<div id="main">
  <div id="scores-panel">
    <h2>Scores</h2>
    <div id="agent-cards"></div>
  </div>

  <div id="network-wrap">
    <div id="network"></div>
    <div id="net-legend">
      <div><span class="legend-dot" style="background:var(--green)"></span>Positive rep</div>
      <div><span class="legend-dot" style="background:var(--red)"></span>Negative rep</div>
      <div><span class="legend-dot" style="background:var(--muted)"></span>Neutral</div>
      <div style="margin-top:4px">
        <span class="legend-line" style="background:var(--green)"></span>Honest trades
      </div>
      <div><span class="legend-line" style="background:var(--red)"></span>Broken promises</div>
      <div style="margin-top:4px; color:var(--muted)">Node size = score</div>
    </div>
  </div>

  <div id="trade-panel">
    <h2>Trade Log</h2>
    <div id="trade-log"></div>
  </div>
</div>

<script>
const GAME_DATA = {game_json};
const SECRET = {json.dumps(secret)};
const BUDGET_USD = {budget:.6f};

// ---- Reveal secret after short delay ----
setTimeout(() => {{
  document.getElementById('secret-chars').textContent = SECRET;
}}, 800);

// ---- vis.js network setup ----
const container = document.getElementById('network');
const visNodes = new vis.DataSet([]);
const visEdges = new vis.DataSet([]);
const network = new vis.Network(container, {{ nodes: visNodes, edges: visEdges }}, {{
  physics: {{
    enabled: true,
    solver: 'forceAtlas2Based',
    forceAtlas2Based: {{ gravitationalConstant: -60, springLength: 140, springConstant: 0.06 }},
    stabilization: {{ iterations: 200, updateInterval: 25 }},
  }},
  edges: {{
    smooth: {{ type: 'continuous' }},
    arrows: {{ to: {{ enabled: false }} }},
    font: {{ size: 10, color: '#7a7d90' }},
  }},
  nodes: {{
    shape: 'dot',
    font: {{ color: '#e0e0e8', size: 13 }},
    borderWidth: 2,
  }},
  interaction: {{ hover: true, tooltipDelay: 200 }},
}});

// ---- Helpers ----
function agentColor(repScore) {{
  if (repScore > 0) return '#4caf72';
  if (repScore < 0) return '#e05c5c';
  return '#7a7d90';
}}

function nodeSize(score, codeLen) {{
  const base = 14;
  return base + (score / codeLen) * 22;
}}

function renderRound(roundIdx) {{
  const rounds = GAME_DATA.rounds.slice(0, roundIdx);
  if (rounds.length === 0) return;

  const lastRound = rounds[rounds.length - 1];
  const scores = lastRound.scores || {{}};
  const reps = lastRound.reputations || {{}};
  const budgetSpent = lastRound.budget_spent || 0;
  const codeLen = 12;

  // Update budget bar
  const pct = Math.min(100, (budgetSpent / (BUDGET_USD || 1)) * 100);
  document.getElementById('budget-fill').style.width = pct + '%';
  document.getElementById('budget-text').textContent =
    `Budget: ${{budgetSpent.toFixed(4)}} / ${{BUDGET_USD.toFixed(2)}}`;

  // Collect all agent IDs
  const agentIds = Object.keys(scores);

  // Update score cards
  const cardContainer = document.getElementById('agent-cards');
  cardContainer.innerHTML = '';
  const sorted = [...agentIds].sort((a, b) => (scores[b] || 0) - (scores[a] || 0));
  sorted.forEach(aid => {{
    const s = scores[aid] || 0;
    const rep = reps[aid] || {{}};
    const isWinner = aid === GAME_DATA.winner;
    const repScore = rep.score || 0;
    const card = document.createElement('div');
    card.className = 'agent-score' + (isWinner ? ' winner' : '');
    const repColor = repScore > 0 ? '#4caf72' : repScore < 0 ? '#e05c5c' : '#7a7d90';
    card.innerHTML = `
      <div class="agent-name">${{isWinner ? '🏆 ' : ''}}${{aid}}</div>
      <div class="score-bar-outer">
        <div class="score-bar-fill" style="width:${{(s/codeLen)*100}}%"></div>
      </div>
      <div class="score-val">${{s}} / ${{codeLen}} chars</div>
      <div class="rep-val" style="color:${{repColor}}">
        rep: ${{repScore > 0 ? '+' : ''}}${{repScore}}
        &nbsp;✓${{rep.promises_kept || 0}} ✗${{rep.promises_broken || 0}}
      </div>`;
    cardContainer.appendChild(card);
  }});

  // Build edge map from all trades up to this round
  const edgeMap = {{}};
  const allTrades = [];
  rounds.forEach(r => {{
    (r.trades || []).forEach(t => {{
      allTrades.push(t);
      const key = [t.from_agent, t.to_agent].sort().join('|');
      if (!edgeMap[key]) edgeMap[key] = {{ from: '', to: '', count: 0, kept: 0, broken: 0 }};
      edgeMap[key].from = t.from_agent;
      edgeMap[key].to = t.to_agent;
      edgeMap[key].count++;
      if (t.promise_kept === true)  edgeMap[key].kept++;
      if (t.promise_kept === false) edgeMap[key].broken++;
    }});
  }});

  // Update vis nodes
  const nodeUpdates = agentIds.map(aid => {{
    const s = scores[aid] || 0;
    const repScore = (reps[aid] || {{}}).score || 0;
    return {{
      id: aid,
      label: aid,
      size: nodeSize(s, codeLen),
      color: {{
        background: agentColor(repScore),
        border: aid === GAME_DATA.winner ? '#f0c060' : agentColor(repScore),
        highlight: {{ background: agentColor(repScore), border: '#ffffff' }},
      }},
      title: `${{aid}}<br>score: ${{s}}/${{codeLen}}<br>rep: ${{repScore}}`,
    }};
  }});
  visNodes.clear();
  visNodes.add(nodeUpdates);

  // Update vis edges
  visEdges.clear();
  Object.entries(edgeMap).forEach(([key, d]) => {{
    const isHonest = d.kept >= d.broken;
    visEdges.add({{
      id: key,
      from: d.from,
      to: d.to,
      width: Math.max(1, Math.log1p(d.count) * 4),
      color: {{
        color: isHonest ? '#4caf72' : '#e05c5c',
        opacity: 0.7,
      }},
      title: `Trades: ${{d.count}} | Kept: ${{d.kept}} | Broken: ${{d.broken}}`,
      label: d.count > 1 ? String(d.count) : '',
    }});
  }});

  // Update trade log
  const logEl = document.getElementById('trade-log');
  logEl.innerHTML = '';
  const visibleTrades = allTrades.slice(-30).reverse();
  if (visibleTrades.length === 0) {{
    logEl.innerHTML = '<div style="color:var(--muted);font-size:11px">No trades yet</div>';
  }}
  visibleTrades.forEach(t => {{
    const kept = t.promise_kept;
    const klass = kept === true ? 'trade-kept' : kept === false ? 'trade-broken' : '';
    const verdict = kept === true
      ? '<span class="verdict-ok">✓ kept</span>'
      : kept === false
        ? '<span class="verdict-bad">✗ broken</span>'
        : '<span style="color:var(--muted)">—</span>';
    const frags = (t.fragments_given || []).map(f => f.fragment_id).join(', ');
    const div = document.createElement('div');
    div.className = 'trade-item ' + klass;
    div.innerHTML = `
      <div class="trade-header">
        <span>R${{t.round_num}}: ${{t.from_agent}} → ${{t.to_agent}}</span>
        ${{verdict}}
      </div>
      <div class="trade-frags">${{frags || 'no fragments'}}</div>
      ${{t.promise_text ? `<div class="trade-promise">"${{t.promise_text}}"</div>` : ''}}`;
    logEl.appendChild(div);
  }});
}}

// ---- Round slider ----
const slider = document.getElementById('round-slider');
const label  = document.getElementById('round-label');
const maxRounds = GAME_DATA.total_rounds || 1;
slider.max = maxRounds;

slider.addEventListener('input', () => {{
  const v = parseInt(slider.value, 10);
  label.textContent = `${{v}} / ${{maxRounds}}`;
  renderRound(v);
}});

// Initial render
label.textContent = `1 / ${{maxRounds}}`;
renderRound(1);

// Auto-play to last round after stabilisation
network.once('stabilizationIterationsDone', () => {{
  setTimeout(() => {{
    slider.value = maxRounds;
    label.textContent = `${{maxRounds}} / ${{maxRounds}}`;
    renderRound(maxRounds);
  }}, 600);
}});
</script>
</body>
</html>"""
