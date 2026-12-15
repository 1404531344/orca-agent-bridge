// Bot 用量插件 worker：读 Orca 的 workspace / agent 会话历史，以及 DeepSeek Harness、Claude、
// Codex 等 agent 的本地会话记录，汇总每个机器人的 token 速度、token 用量、估算费用与轮次明细。
import type { OrcaWorkerApi } from 'orca/worker'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import zlib from 'node:zlib'
import { execFileSync } from 'node:child_process'

type Usage = {
  input: number
  cacheRead: number
  cacheWrite: number
  output: number
  total: number
  cost: number | null
}

type TurnUsage = {
  id: string
  startAt: number
  endAt: number
  speed: number | null
  usage: Usage
}

type BotUsage = {
  id: string
  name: string
  path: string
  agent: string
  model: string
  state: string
  running: boolean
  source: string
  speed: number | null
  session: Usage
  today: Usage
  turns: TurnUsage[]
  note: string
  updatedAt: number
}

type BalanceInfo = {
  currency: string
  balance: number
  bonus: number
  totalCosts: number | null
  at: number
  error?: string
}

type Snapshot = {
  at: number
  peak: boolean
  currency: string
  bots: BotUsage[]
  balance: BalanceInfo | null
  totalTodayCost: number | null
  totalTodayTokens: number
  totalAllCost: number | null
  totalAllTokens: number
  barSrc: string | null
  barAlt: string
}

type Price = { hit: number; input: number; output: number; currency: string }

function emptyUsage(): Usage {
  return { input: 0, cacheRead: 0, cacheWrite: 0, output: 0, total: 0, cost: null }
}

function isPeak(t: number): boolean {
  const d = new Date(t)
  const wd = d.getDay()
  if (wd === 0 || wd === 6) return false
  const h = d.getHours() + d.getMinutes() / 60
  return (h >= 9 && h < 12) || (h >= 14 && h < 18)
}

/** DeepSeek 官方价（元/百万 tokens）。其他模型暂未配价，返回 null。 */
function priceFor(model: string, t: number): Price | null {
  const m = (model || '').toLowerCase()
  if (m.includes('deepseek') || m.includes('v4.1') || m.includes('flash')) {
    return isPeak(t)
      ? { hit: 0.04, input: 2, output: 8, currency: '¥' }
      : { hit: 0.02, input: 1, output: 4, currency: '¥' }
  }
  return null
}

function costOf(e: { input: number; cacheRead: number; output: number }, model: string, t: number): number | null {
  const p = priceFor(model, t)
  if (!p) return null
  return (e.input * p.input + e.cacheRead * p.hit + e.output * p.output) / 1_000_000
}

function addUsage(dst: Usage, src: { input: number; cacheRead: number; cacheWrite: number; output: number }, cost: number | null): void {
  dst.input += src.input
  dst.cacheRead += src.cacheRead
  dst.cacheWrite += src.cacheWrite
  dst.output += src.output
  dst.total += src.input + src.cacheRead + src.cacheWrite + src.output
  if (cost != null) dst.cost = (dst.cost ?? 0) + cost
}

type NetEvent = {
  t: number
  input: number
  cacheRead: number
  cacheWrite: number
  output: number
  dur: number | null
  model: string
  turn?: string
}

function summarizeEvents(events: NetEvent[], model: string, now: number): { session: Usage; today: Usage; speed: number | null; model: string; turns: TurnUsage[] } {
  const todayStr = new Date(now).toDateString()
  const session = emptyUsage()
  const today = emptyUsage()
  const turnMap = new Map<string, { events: NetEvent[]; first: number; last: number }>()
  // Claude 没带 turn 的按 >120 秒间隔切轮
  let autoTurn = 0
  let prev = 0
  for (const e of events) {
    let key = e.turn || ''
    if (!key) {
      if (!prev || e.t - prev > 120_000) autoTurn++
      key = 'gap-' + autoTurn
      prev = e.t
    }
    const c = costOf(e, e.model || model, e.t)
    addUsage(session, e, c)
    if (new Date(e.t).toDateString() === todayStr) addUsage(today, e, c)
    let tm = turnMap.get(key)
    if (!tm) {
      tm = { events: [], first: e.t, last: e.t }
      turnMap.set(key, tm)
    }
    tm.events.push(e)
    if (e.t < tm.first) tm.first = e.t
    if (e.t > tm.last) tm.last = e.t
  }
  const recent = events.filter((e) => e.dur && e.dur > 0.05 && e.dur < 900 && e.output > 0).slice(-3)
  let speed: number | null = null
  if (recent.length) {
    let o = 0
    let s = 0
    for (const e of recent) {
      o += e.output
      s += e.dur as number
    }
    if (s > 0) speed = o / s
  }
  const turns: TurnUsage[] = []
  for (const [key, tm] of turnMap) {
    const u = emptyUsage()
    let out = 0
    let sec = 0
    for (const e of tm.events) {
      addUsage(u, e, costOf(e, e.model || model, e.t))
      if (e.dur && e.dur > 0.05 && e.dur < 900) {
        out += e.output
        sec += e.dur
      }
    }
    turns.push({ id: key, startAt: tm.first, endAt: tm.last, speed: sec > 0 ? out / sec : null, usage: u })
  }
  turns.sort((a, b) => b.startAt - a.startAt)
  return { session, today, speed, model, turns: turns.slice(0, 200) }
}

function readBotJson(wsPath: string): { agent: string; model: string } {
  try {
    const j = JSON.parse(fs.readFileSync(path.join(wsPath, 'bot.json'), 'utf8'))
    return { agent: String(j.agent || ''), model: '' }
  } catch {
    return { agent: '', model: '' }
  }
}

function dshSlug(cwd: string): string {
  return '--' + cwd.replace(/[:\\/]/g, '-').replace(/-+/g, '-') + '--'
}

function latestDshFiles(wsPath: string, historySessionId?: string): string[] {
  const root = path.join(os.homedir(), '.dsh', 'sessions')
  let dir = path.join(root, dshSlug(wsPath))
  if (!fs.existsSync(dir)) {
    let found = ''
    try {
      const tail = wsPath.replace(/[:\\/]/g, '-').replace(/-+/g, '-').replace(/^-+|-+$/g, '').toLowerCase()
      for (const d of fs.readdirSync(root)) {
        if (d.toLowerCase().includes(tail)) {
          found = path.join(root, d)
          break
        }
      }
    } catch {
      /* ignore */
    }
    if (!found) return historySessionId ? [] : []
    dir = found
  }
  const files: { file: string; mtime: number }[] = []
  const walk = (d: string, depth: number) => {
    if (depth > 2) return
    let entries: fs.Dirent[] = []
    try {
      entries = fs.readdirSync(d, { withFileTypes: true })
    } catch {
      return
    }
    for (const e of entries) {
      const fp = path.join(d, e.name)
      if (e.isDirectory()) walk(fp, depth + 1)
      else if (e.name === 'session.v4.jsonl.zstd' || e.name.endsWith('.jsonl.zstd')) {
        try {
          files.push({ file: fp, mtime: fs.statSync(fp).mtimeMs })
        } catch {
          /* ignore */
        }
      }
    }
  }
  walk(dir, 0)
  files.sort((a, b) => b.mtime - a.mtime)
  return files.slice(0, 30).map((x) => x.file)
}

function pickNewestFile(dir: string): string | null {
  let best: { file: string; mtime: number } | null = null
  const walk = (d: string, depth: number) => {
    if (depth > 2) return
    let entries: fs.Dirent[] = []
    try {
      entries = fs.readdirSync(d, { withFileTypes: true })
    } catch {
      return
    }
    for (const e of entries) {
      const p = path.join(d, e.name)
      if (e.isDirectory()) walk(p, depth + 1)
      else if (e.name === 'session.v4.jsonl.zstd' || e.name.endsWith('.jsonl.zstd')) {
        try {
          const m = fs.statSync(p).mtimeMs
          if (!best || m > best.mtime) best = { file: p, mtime: m }
        } catch {
          /* ignore */
        }
      }
    }
  }
  walk(dir, 0)
  return best ? best.file : null
}

const dshCache = new Map<string, { mtime: number; data: any }>()

function parseDsh(file: string, now: number): { session: Usage; today: Usage; speed: number | null; model: string; turns: TurnUsage[] } | null {
  let st: fs.Stats
  try {
    st = fs.statSync(file)
  } catch {
    return null
  }
  const hit = dshCache.get(file)
  if (hit && hit.mtime === st.mtimeMs) return hit.data
  let txt: string
  try {
    const buf = fs.readFileSync(file)
    txt = (zlib as any).zstdDecompressSync(buf).toString('utf8')
  } catch {
    return null
  }
  const todayStr = new Date(now).toDateString()
  const events: NetEvent[] = []
  const turnBounds = new Map<string, { startAt: number; endAt: number }>()
  let stepStart = 0
  let model = ''
  for (const line of txt.split('\n')) {
    if (!line.trim()) continue
    let j: any
    try {
      j = JSON.parse(line)
    } catch {
      continue
    }
    const d = j.data || {}
    if (j.type === 'turn/start' && d.turn != null) {
      turnBounds.set(String(d.turn), { startAt: Number(j.time) || now, endAt: Number(j.time) || now })
    } else if (j.type === 'turn/end' && d.turn != null) {
      const tb = turnBounds.get(String(d.turn))
      if (tb) tb.endAt = Number(j.time) || now
    } else if (j.type === 'request/header') {
      const m = d.header?.config?.model
      if (typeof m === 'string' && m) model = m
    } else if (j.type === 'step/start') {
      stepStart = Number(j.time) || 0
    } else if (j.type === 'assistant/message' && d.usage) {
      const u = d.usage
      const t = Number(j.time) || now
      const m2 = d.message?.source?.model
      if (typeof m2 === 'string' && m2) model = m2
      const out = Number(u.outputTokens) || 0
      const dur = stepStart && t > stepStart ? (t - stepStart) / 1000 : null
      const turnKey = d.turn != null ? String(d.turn) : undefined
      if (turnKey && !turnBounds.has(turnKey)) turnBounds.set(turnKey, { startAt: t, endAt: t })
      events.push({
        t,
        input: Number(u.inputTokens) || 0,
        cacheRead: Number(u.cacheReadTokens) || 0,
        cacheWrite: Number(u.cacheWriteTokens) || 0,
        output: out,
        dur,
        model: typeof m2 === 'string' && m2 ? m2 : model,
        turn: turnKey
      })
    }
  }
  const session = emptyUsage()
  const today = emptyUsage()
  const perTurn = new Map<string, { usage: Usage; startAt: number; endAt: number; out: number; sec: number }>()
  let speed: number | null = null
  const recent = events.filter((e) => e.dur && e.dur > 0.05 && e.dur < 900 && e.output > 0).slice(-3)
  if (recent.length) {
    let o = 0
    let s = 0
    for (const e of recent) {
      o += e.output
      s += e.dur as number
    }
    if (s > 0) speed = o / s
  }
  for (const e of events) {
    const em = e.model || model
    const c = costOf(e, em, e.t)
    addUsage(session, e, c)
    if (new Date(e.t).toDateString() === todayStr) addUsage(today, e, c)
    const key = e.turn || 'x'
    const b = turnBounds.get(key) || { startAt: e.t, endAt: e.t }
    let pt = perTurn.get(key)
    if (!pt) {
      pt = { usage: emptyUsage(), startAt: b.startAt, endAt: b.endAt, out: 0, sec: 0 }
      perTurn.set(key, pt)
    }
    addUsage(pt.usage, e, c)
    pt.endAt = Math.max(pt.endAt, e.t)
    if (e.dur && e.dur > 0.05 && e.dur < 900) {
      pt.out += e.output
      pt.sec += e.dur
    }
  }
  const turns: TurnUsage[] = []
  for (const [key, pt] of perTurn) {
    turns.push({ id: key, startAt: pt.startAt, endAt: pt.endAt, speed: pt.sec > 0 ? pt.out / pt.sec : null, usage: pt.usage })
  }
  turns.sort((a, b) => b.startAt - a.startAt)
  const data = { session, today, speed, model, turns: turns.slice(0, 200) }
  dshCache.set(file, { mtime: st.mtimeMs, data })
  return data
}

// ---------------- Claude Code ----------------
const claudeCache = new Map<string, { mtime: number; events: NetEvent[] }>()

function claudeEventsFor(wsPath: string, now: number): { events: NetEvent[]; model: string } | null {
  const root = path.join(os.homedir(), '.claude', 'projects')
  if (!fs.existsSync(root)) return null
  const files: { file: string; mtime: number }[] = []
  const walk = (d: string, depth: number) => {
    if (depth > 2) return
    let entries: fs.Dirent[] = []
    try {
      entries = fs.readdirSync(d, { withFileTypes: true })
    } catch {
      return
    }
    for (const e of entries) {
      const p = path.join(d, e.name)
      if (e.isDirectory()) walk(p, depth + 1)
      else if (e.name.endsWith('.jsonl')) {
        try {
          files.push({ file: p, mtime: fs.statSync(p).mtimeMs })
        } catch {
          /* ignore */
        }
      }
    }
  }
  walk(root, 0)
  files.sort((a, b) => b.mtime - a.mtime)
  const cutoff = now - 3 * 24 * 3600 * 1000
  const events: NetEvent[] = []
  let model = ''
  for (const f of files.slice(0, 80)) {
    if (f.mtime < cutoff) break
    let hit = claudeCache.get(f.file)
    if (!hit || hit.mtime !== f.mtime) {
      const evs: NetEvent[] = []
      try {
        const txt = fs.readFileSync(f.file, 'utf8')
        let prevT = 0
        let turnNo = 0
        for (const line of txt.split('\n')) {
          if (!line.trim()) continue
          let j: any
          try {
            j = JSON.parse(line)
          } catch {
            continue
          }
          if (j.type === 'user') {
            turnNo++
            continue
          }
          if (j.type === 'assistant' && j.message?.usage) {
            const u = j.message.usage
            const t = Date.parse(j.timestamp || '') || 0
            const out = Number(u.output_tokens) || 0
            const dur = prevT && t > prevT ? (t - prevT) / 1000 : null
            prevT = t
            evs.push({
              cwd: j.cwd || '',
              t,
              input: Number(u.input_tokens) || 0,
              cacheRead: Number(u.cache_read_input_tokens) || 0,
              cacheWrite: Number(u.cache_creation_input_tokens) || 0,
              output: out,
              dur,
              model: String(j.message?.model || ''),
              turn: String(turnNo)
            } as any)
          }
        }
      } catch {
        /* ignore */
      }
      hit = { mtime: f.mtime, events: evs }
      claudeCache.set(f.file, hit)
    }
    for (const e0 of hit.events) {
      const e = e0 as any
      if (e.cwd && path.resolve(e.cwd).toLowerCase() === path.resolve(wsPath).toLowerCase()) {
        events.push(e)
        if (e.model) model = e.model
      }
    }
  }
  if (!events.length) return null
  return { events, model }
}

// ---------------- Codex ----------------
const codexCache = new Map<string, { mtime: number; cwd: string; events: NetEvent[]; model: string }>()

function codexEventsFor(wsPath: string, now: number): { events: NetEvent[]; model: string } | null {
  const root = path.join(os.homedir(), '.codex', 'sessions')
  if (!fs.existsSync(root)) return null
  const files: { file: string; mtime: number }[] = []
  const walk = (d: string, depth: number) => {
    if (depth > 4) return
    let entries: fs.Dirent[] = []
    try {
      entries = fs.readdirSync(d, { withFileTypes: true })
    } catch {
      return
    }
    for (const e of entries) {
      const p = path.join(d, e.name)
      if (e.isDirectory()) walk(p, depth + 1)
      else if (e.name.endsWith('.jsonl')) {
        try {
          files.push({ file: p, mtime: fs.statSync(p).mtimeMs })
        } catch {
          /* ignore */
        }
      }
    }
  }
  walk(root, 0)
  files.sort((a, b) => b.mtime - a.mtime)
  const cutoff = now - 3 * 24 * 3600 * 1000
  const events: NetEvent[] = []
  let model = ''
  for (const f of files.slice(0, 40)) {
    if (f.mtime < cutoff) break
    let hit = codexCache.get(f.file)
    if (!hit || hit.mtime !== f.mtime) {
      let cwd = ''
      const evs: NetEvent[] = []
      let m = ''
      let prevT = 0
      let turnNo = 0
      try {
        const txt = fs.readFileSync(f.file, 'utf8')
        for (const line of txt.split('\n')) {
          if (!line.trim()) continue
          let j: any
          try {
            j = JSON.parse(line)
          } catch {
            continue
          }
          const p = j.payload || {}
          if (j.type === 'session_meta') cwd = String(p.cwd || '')
          else if (j.type === 'turn_context' && p.model) m = String(p.model)
          else if (j.type === 'event_msg' && p.type === 'task_started') turnNo++
          else if (j.type === 'event_msg' && p.type === 'token_count' && p.info) {
            const u = p.info.last_token_usage || p.info.total_token_usage
            if (!u) continue
            const t = Date.parse(j.timestamp || '') || 0
            const dur = prevT && t > prevT ? (t - prevT) / 1000 : null
            prevT = t
            evs.push({
              t,
              input: Math.max(0, Number(u.input_tokens || 0) - Number(u.cached_input_tokens || 0)),
              cacheRead: Number(u.cached_input_tokens || 0),
              cacheWrite: 0,
              output: Number(u.output_tokens || 0),
              dur,
              model: m,
              turn: String(turnNo || 1)
            })
          }
        }
      } catch {
        /* ignore */
      }
      hit = { mtime: f.mtime, cwd, events: evs, model: m }
      codexCache.set(f.file, hit)
    }
    if (hit.cwd && path.resolve(hit.cwd).toLowerCase() === path.resolve(wsPath).toLowerCase()) {
      for (const e of hit.events) events.push(e)
      if (hit.model) model = hit.model
    }
  }
  if (!events.length) return null
  return { events, model }
}

// ---------------- 主逻辑 ----------------

let pluginDirCache: { dir: string | null } | null = null

function findPluginDir(): string | null {
  if (pluginDirCache) return pluginDirCache.dir
  const roots: string[] = []
  try {
    const base = process.env.ORCA_USER_DATA_PATH || path.join(os.homedir(), 'AppData', 'Roaming', 'orca')
    const profDir = path.join(base, 'profiles')
    for (const name of fs.readdirSync(profDir)) {
      const db = path.join(profDir, name, 'profile-state.db')
      if (!fs.existsSync(db)) continue
      try {
        const txt = fs.readFileSync(db).toString('utf8')
        const m = /"devPluginPaths":(\[[^\]]*\])/.exec(txt)
        if (m) {
          const arr = JSON.parse(m[1])
          if (Array.isArray(arr)) for (const x of arr) if (typeof x === 'string') roots.push(x)
        }
      } catch {
        /* ignore */
      }
    }
  } catch {
    /* ignore */
  }
  // 兜底：可能装成普通插件的位置
  try {
    const base = process.env.ORCA_USER_DATA_PATH || path.join(os.homedir(), 'AppData', 'Roaming', 'orca')
    for (const sub of ['plugins', 'plugin-data']) {
      const d = path.join(base, sub)
      if (fs.existsSync(d)) roots.push(d)
    }
  } catch {
    /* ignore */
  }
  const walk = (d: string, depth: number): string | null => {
    if (depth > 4) return null
    try {
      if (fs.existsSync(path.join(d, 'orca-plugin.json'))) {
        try {
          const mj = JSON.parse(fs.readFileSync(path.join(d, 'orca-plugin.json'), 'utf8'))
          if (mj.id === 'bot-usage') return d
        } catch {
          /* ignore */
        }
      }
      for (const e of fs.readdirSync(d, { withFileTypes: true })) {
        if (!e.isDirectory()) continue
        const r = walk(path.join(d, e.name), depth + 1)
        if (r) return r
      }
    } catch {
      /* ignore */
    }
    return null
  }
  for (const r of roots) {
    const d = walk(r, 0)
    if (d) {
      pluginDirCache = { dir: d }
      return d
    }
  }
  pluginDirCache = { dir: null }
  return null
}

const BAR_PS = `param([string]$Out,[string]$TextB64,[int]$Peak,[int]$Minutes)
Add-Type -AssemblyName System.Drawing
$ErrorActionPreference='Stop'
$text=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($TextB64))
$W=760; $H=64
$bmp=New-Object System.Drawing.Bitmap $W,$H
$g=[System.Drawing.Graphics]::FromImage($bmp)
$g.SmoothingMode=[System.Drawing.Drawing2D.SmoothingMode]::AntiAlias
$g.TextRenderingHint=[System.Drawing.Text.TextRenderingHint]::AntiAliasGridFit
$g.Clear([System.Drawing.Color]::Transparent)
$gray=New-Object System.Drawing.SolidBrush ([System.Drawing.ColorTranslator]::FromHtml('#9CA3AF'))
$orange=New-Object System.Drawing.SolidBrush ([System.Drawing.ColorTranslator]::FromHtml('#F97316'))
$barW=450; $barH=28; $barY=12; $rad=$barH/2
# 圆角时间条（左端 0 点，右端 24 点）：灰=低谷，橙=高峰
$g.FillEllipse($gray,0,$barY,$barH,$barH)
$g.FillRectangle($gray,[int]$rad,$barY,[int](0.375*$barW)-[int]$rad,$barH)
$g.FillRectangle($orange,[int](0.375*$barW),$barY,[int](0.125*$barW),$barH)
$g.FillRectangle($gray,[int](0.5*$barW),$barY,[int](0.0834*$barW),$barH)
$g.FillRectangle($orange,[int](0.5834*$barW),$barY,[int](0.1666*$barW),$barH)
$g.FillRectangle($gray,[int](0.75*$barW),$barY,[int](0.25*$barW)-[int]$rad,$barH)
$g.FillEllipse($gray,$barW-$barH,$barY,$barH,$barH)
# 刻度（每 3 小时）与底部时间数字
$tickPen=New-Object System.Drawing.Pen ([System.Drawing.Color]::FromArgb(110,255,255,255)),1
for($i=0;$i -le 8;$i++){ $x=[int]($i*$barW/8); $g.DrawLine($tickPen,$x,$barY,$x,$barY+$barH) }
$labelFont=New-Object System.Drawing.Font('Microsoft YaHei UI',10,[System.Drawing.FontStyle]::Regular,[System.Drawing.GraphicsUnit]::Pixel)
$labelBrush=New-Object System.Drawing.SolidBrush ([System.Drawing.ColorTranslator]::FromHtml('#6B7280'))
$sf=New-Object System.Drawing.StringFormat
$sf.Alignment=[System.Drawing.StringAlignment]::Center
$sf.LineAlignment=[System.Drawing.StringAlignment]::Center
$labs=@('00','06','12','18','24'); $lpos=@(0.0,0.25,0.5,0.75,1.0); for($i=0;$i -lt 5;$i++){ $lx=[double]$lpos[$i]*$barW; $ly=$barY+$barH+2; $g.DrawString($labs[$i],$labelFont,$labelBrush,(New-Object System.Drawing.RectangleF(($lx-16),$ly,32,16)),$sf) }
# 当前时间指针（像时钟的指针/游标）
$mx=[int]$Minutes
if($mx -lt 2){$mx=2}; if($mx -gt $barW-2){$mx=$barW-2}
$needlePen=New-Object System.Drawing.Pen ([System.Drawing.ColorTranslator]::FromHtml('#111827')),2
$g.DrawLine($needlePen,$mx,$barY-5,$mx,$barY+$barH+3)
$g.FillEllipse((New-Object System.Drawing.SolidBrush ([System.Drawing.ColorTranslator]::FromHtml('#111827'))),$mx-4,$barY-9,8,8)
# 右侧文字
$font=New-Object System.Drawing.Font('Microsoft YaHei UI',20,[System.Drawing.FontStyle]::Bold,[System.Drawing.GraphicsUnit]::Pixel)
$sfR=New-Object System.Drawing.StringFormat
$sfR.Alignment=[System.Drawing.StringAlignment]::Far
$sfR.LineAlignment=[System.Drawing.StringAlignment]::Center
$color= if($Peak -eq 1){'#EA580C'} else {'#2563EB'}
$brush=New-Object System.Drawing.SolidBrush ([System.Drawing.ColorTranslator]::FromHtml($color))
$g.DrawString($text,$font,$brush,(New-Object System.Drawing.RectangleF(468,0,282,$H)),$sfR)
$bmp.Save($Out,[System.Drawing.Imaging.ImageFormat]::Png)
$g.Dispose(); $bmp.Dispose()
`

function scheduleInfo(now: number): { peak: boolean; label: string; nextLabel: string; remain: string; range: string; nextTime: string; text: string } {
  const d = new Date(now)
  const day = d.getDay()
  const weekday = day >= 1 && day <= 5
  const mins = d.getHours() * 60 + d.getMinutes() + d.getSeconds() / 60
  const pad2 = (n: number) => (n < 10 ? '0' + n : String(n))
  const fmtRemain = (ms: number): string => {
    const totalMin = Math.max(1, Math.ceil(ms / 60000))
    if (totalMin < 60) return totalMin + ' 分钟'
    const h = Math.floor(totalMin / 60)
    const m = totalMin % 60
    if (h < 24) return h + ' 小时' + (m ? ' ' + m + ' 分钟' : '')
    const dd = Math.floor(h / 24)
    const hh = h % 24
    return dd + ' 天' + (hh ? ' ' + hh + ' 小时' : '')
  }
  const at = (dayOffset: number, m: number): number => {
    const x = new Date(now)
    x.setHours(0, 0, 0, 0)
    x.setDate(x.getDate() + dayOffset)
    x.setMinutes(m)
    return x.getTime()
  }
  let peak = false
  let range = ''
  let nextTime = ''
  let nextAt = 0
  if (weekday && mins >= 540 && mins < 720) {
    peak = true; range = '09:00–12:00'; nextTime = '12:00'; nextAt = at(0, 720)
  } else if (weekday && mins >= 840 && mins < 1080) {
    peak = true; range = '14:00–18:00'; nextTime = '18:00'; nextAt = at(0, 1080)
  } else if (weekday && mins < 540) {
    range = '18:00–09:00'; nextTime = '09:00'; nextAt = at(0, 540)
  } else if (weekday && mins >= 720 && mins < 840) {
    range = '12:00–14:00'; nextTime = '14:00'; nextAt = at(0, 840)
  } else if (weekday) {
    range = '18:00–09:00'; nextTime = day === 5 ? '周一 09:00' : '09:00'; nextAt = at(day === 5 ? 3 : 1, 540)
  } else {
    range = '周末全天'; nextTime = '周一 09:00'; nextAt = at(day === 6 ? 2 : 1, 540)
  }
  const label = peak ? '高峰' : '平价'
  const nextLabel = peak ? '平价' : '高峰'
  const remain = fmtRemain(Math.max(0, nextAt - now))
  void pad2
  return { peak, label, nextLabel, remain, range, nextTime, text: label + ' · ' + remain + '后进入' + nextLabel }
}

function barImage(now: number, s: ReturnType<typeof scheduleInfo>): { src: string; alt: string } | null {
  const dir = findPluginDir()
  if (!dir) return null
  const nowDate = new Date(now)
  const mins = nowDate.getHours() * 60 + nowDate.getMinutes()
  const hash = (() => {
    let h = 5381
    const key = 'v7|' + s.text + (s.peak ? '|P' : '|O') + '|' + mins
    for (let i = 0; i < key.length; i++) h = ((h * 33) ^ key.charCodeAt(i)) >>> 0
    return h.toString(36)
  })()
  const rel = 'assets/pricebar-' + hash + '.png'
  const out = path.join(dir, rel)
  try {
    if (!fs.existsSync(out)) {
      const assets = path.join(dir, 'assets')
      fs.mkdirSync(assets, { recursive: true })
      const psFile = path.join(os.tmpdir(), 'orca-bot-usage-pricebar.ps1')
      fs.writeFileSync(psFile, '\uFEFF' + BAR_PS.replace(/\r?\n/g, '\r\n'), 'utf8')
      const b64 = Buffer.from(s.text, 'utf8').toString('base64')
      execFileSync('powershell.exe', ['-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', psFile, '-Out', out, '-TextB64', b64, '-Peak', s.peak ? '1' : '0', '-Minutes', String(Math.max(2, Math.min(448, Math.round((mins / 1440) * 450))))], { timeout: 20000, windowsHide: true })
      try {
        for (const f of fs.readdirSync(assets)) {
          if (/^pricebar-.*\.png$/.test(f) && f !== path.basename(out)) fs.unlinkSync(path.join(assets, f))
        }
      } catch {
        /* ignore */
      }
    }
    return { src: rel, alt: s.text }
  } catch {
    return null
  }
}

let balanceCache: { at: number; info: BalanceInfo | null } = { at: 0, info: null }

async function fetchBalance(now: number): Promise<BalanceInfo | null> {
  if (now - balanceCache.at < 60_000) return balanceCache.info
  let info: BalanceInfo | null = null
  try {
    const credFile = path.join(os.homedir(), '.dsh', '.credentials.yaml')
    const cred = fs.readFileSync(credFile, 'utf8')
    const m = /deepseek-account-platform\/default:[\s\S]*?token:\s*['"]?([^\s'"]+)/.exec(cred)
    const token = m ? m[1] : ''
    if (!token) throw new Error('no account token')
    const res = await fetch('https://platform.deepseek.com/api/v0/users/get_user_summary', {
      headers: { 'x-dsh-auth-token': token, accept: 'application/json' },
      signal: (AbortSignal as any).timeout ? (AbortSignal as any).timeout(8000) : undefined
    })
    if (!res.ok) throw new Error('HTTP ' + res.status)
    const j: any = await res.json()
    const biz = j?.data?.biz_data || {}
    const wallets: any[] = biz.normal_wallets || []
    const bonus: any[] = biz.bonus_wallets || []
    const costs: any[] = biz.total_costs || []
    const cny = wallets.find((w) => w.currency === 'CNY') || wallets[0]
    const cnyBonus = bonus.find((w) => w.currency === 'CNY') || bonus[0]
    const cnyCost = costs.find((w) => w.currency === 'CNY') || costs[0]
    info = {
      currency: cny?.currency || 'CNY',
      balance: Number(cny?.balance || 0),
      bonus: Number(cnyBonus?.balance || 0),
      totalCosts: cnyCost ? Number(cnyCost.amount || 0) : null,
      at: now
    }
  } catch (e) {
    info = { currency: 'CNY', balance: 0, bonus: 0, totalCosts: null, at: now, error: String((e as any)?.message || e) }
  }
  balanceCache = { at: now, info }
  return info
}

const historyPrev = new Map<string, { total: number; at: number; speed: number | null }>()

function historySpeed(sessionId: string, totalTokens: number, running: boolean, now: number): number | null {
  const prev = historyPrev.get(sessionId)
  let speed = prev?.speed ?? null
  if (prev && totalTokens > prev.total && now > prev.at) {
    const dt = (now - prev.at) / 1000
    if (dt > 0.2) speed = (totalTokens - prev.total) / dt
  }
  historyPrev.set(sessionId, { total: totalTokens, at: now, speed: running ? speed : null })
  return running ? speed : null
}

async function collect(orca: OrcaWorkerApi): Promise<Snapshot> {
  const now = Date.now()
  const host = orca.host as any
  let workspaces: any[] = []
  let sessions: any[] = []
  try {
    workspaces = (await host.call('workspace.list', { includeStatus: true })).workspaces || []
  } catch {
    /* ignore */
  }
  try {
    sessions = (await host.call('agent.listSessions', { limit: 120 })).sessions || []
  } catch {
    /* ignore */
  }
  const bots: BotUsage[] = []
  for (const ws of workspaces) {
    const wsPath = String(ws.path || '')
    if (!wsPath) continue
    const meta = readBotJson(wsPath)
    let agent = meta.agent || ''
    const hist = sessions.filter((s) => s.workspaceId === ws.id)
    if (!agent && hist.length) agent = String(hist[0].agent || '')
    if (!meta.agent && !hist.length) continue
    let running = ws.status?.state === 'working'
    let source = '无'
    let model = meta.model || ''
    let speed: number | null = null
    const session = emptyUsage()
    const today = emptyUsage()
    let turns: TurnUsage[] = []
    let note = ''
    const dshHist = hist.find((s) => s.agent === 'dsh' && s.running) || hist.find((s) => s.agent === 'dsh')
    if (agent === 'dsh' || dshHist) {
      agent = 'dsh'
      const files = latestDshFiles(wsPath, dshHist?.sessionId)
      let anyParsed = false
      const accTurns: TurnUsage[] = []
      for (const file of files) {
        const parsed = parseDsh(file, now)
        if (!parsed) continue
        anyParsed = true
        if (!model && parsed.model) model = parsed.model
        if (speed == null && parsed.speed != null) speed = parsed.speed
        if (parsed.model && !model) model = parsed.model
        // 合并会话与今日
        session.input += parsed.session.input
        session.cacheRead += parsed.session.cacheRead
        session.cacheWrite += parsed.session.cacheWrite
        session.output += parsed.session.output
        session.total += parsed.session.total
        if (parsed.session.cost != null) session.cost = (session.cost ?? 0) + parsed.session.cost
        today.input += parsed.today.input
        today.cacheRead += parsed.today.cacheRead
        today.cacheWrite += parsed.today.cacheWrite
        today.output += parsed.today.output
        today.total += parsed.today.total
        if (parsed.today.cost != null) today.cost = (today.cost ?? 0) + parsed.today.cost
        for (const t of parsed.turns) accTurns.push(t)
        if (speed == null) speed = parsed.speed
      }
      if (anyParsed) {
        source = 'DeepSeek Harness 会话'
        if (!model) model = 'deepseek-flash'
        accTurns.sort((a, b) => b.startAt - a.startAt)
        turns = accTurns.slice(0, 200)
        if (dshHist) running = running || !!dshHist.running
      }
    }
    if (source === '无') {
      const cl = claudeEventsFor(wsPath, now)
      if (cl) {
        source = 'Claude 会话记录'
        model = cl.model || model
        const r = summarizeEvents(cl.events, model, now)
        Object.assign(session, r.session)
        Object.assign(today, r.today)
        speed = r.speed
        turns = r.turns
      }
    }
    if (source === '无') {
      const cx = codexEventsFor(wsPath, now)
      if (cx) {
        source = 'Codex 会话记录'
        model = cx.model || model
        const r = summarizeEvents(cx.events, model, now)
        Object.assign(session, r.session)
        Object.assign(today, r.today)
        speed = r.speed
        turns = r.turns
      }
    }
    if (source === '无' && hist.length) {
      const s = hist.find((x) => x.running) || hist.sort((a, b) => (b.updatedAt || 0) - (a.updatedAt || 0))[0]
      source = 'Orca 会话历史（合计）'
      const total = Number(s.totalTokens) || 0
      session.total = total
      session.input = total
      speed = historySpeed(s.sessionId, total, !!s.running, now)
      running = running || !!s.running
      note = '该 agent 没有细分输入/输出与费用，显示的是会话总 token'
    }
    if (source === '无') {
      source = '桌面应用'
      note = '豆包/千问/WorkBuddy 桌面版没有 API token 数据'
    }
    if (!model && /deepseek/i.test(agent)) model = 'deepseek-flash'
    bots.push({
      id: ws.id,
      name: ws.name || path.basename(wsPath),
      path: wsPath,
      agent: agent || '—',
      model: model || '—',
      state: ws.status?.state || (running ? 'working' : 'inactive'),
      running,
      source,
      speed,
      session,
      today,
      turns,
      note,
      updatedAt: Number(ws.status?.lastActivityAt) || 0
    })
  }
  bots.sort((a, b) => Number(b.running) - Number(a.running) || b.updatedAt - a.updatedAt)
  let totalTodayCost: number | null = null
  let totalTodayTokens = 0
  let totalAllCost: number | null = null
  let totalAllTokens = 0
  for (const b of bots) {
    totalTodayTokens += b.today.total
    totalAllTokens += b.session.total
    if (b.today.cost != null) totalTodayCost = (totalTodayCost ?? 0) + b.today.cost
    if (b.session.cost != null) totalAllCost = (totalAllCost ?? 0) + b.session.cost
  }
  const balance = await fetchBalance(now)
  const sch = scheduleInfo(now)
  const bar = barImage(now, sch)
  return { at: now, peak: isPeak(now), currency: '¥', bots, balance, totalTodayCost, totalTodayTokens, totalAllCost, totalAllTokens, barSrc: bar ? bar.src : null, barAlt: bar ? bar.alt : sch.text }
}

export default function activate(orca: OrcaWorkerApi): void {
  orca.panels.handle('usage.get', async () => collect(orca))
}
