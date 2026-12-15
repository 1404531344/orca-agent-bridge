import {
  atom,
  Badge,
  Box,
  Card,
  Collapsible,
  Heading,
  Image,
  Input,
  KeyValue,
  plugin,
  read,
  Row,
  set,
  Stack,
  Table,
  Text,
  update,
  type PanelContext
} from 'orca'
import type { BotUsageItem, TurnUsageItem, UsageSnapshot } from './protocol'

const snapshot = atom<UsageSnapshot | null>(null)
const errorText = atom<string>('')
const queries = atom<Record<string, string>>({})

async function refresh(): Promise<void> {
  try {
    const s = await plugin.request('usage.get')
    set(snapshot, s)
    set(errorText, '')
  } catch (e) {
    set(errorText, String((e as Error)?.message || e))
  }
}

export function setup(ctx: PanelContext): void {
  void refresh()
  const timer = setInterval(() => void refresh(), 3000)
  ctx.subscriptions.push({
    dispose: () => clearInterval(timer)
  })
}

function tok(n: number): string {
  if (n >= 1_000_000) return (n / 1_000_000).toFixed(2) + 'M'
  if (n >= 1_000) return (n / 1_000).toFixed(1) + 'K'
  return String(Math.round(n))
}

function money(c: number | null): string {
  return c == null ? '—' : '¥' + c.toFixed(4)
}

function speedText(s: number | null): string {
  return s == null ? '—' : s.toFixed(1) + ' tok/s'
}

/** 缓存命中率 = 缓存命中 token ÷ 全部输入 token（未命中输入 + 缓存读 + 缓存写）；没有输入数据时为 null。 */
function hitRate(u: { input: number; cacheRead: number; cacheWrite: number }): number | null {
  const prompt = u.input + u.cacheRead + u.cacheWrite
  if (prompt <= 0) return null
  return u.cacheRead / prompt
}

function hitText(u: { input: number; cacheRead: number; cacheWrite: number }): string {
  const r = hitRate(u)
  return r == null ? '—' : (r * 100).toFixed(1) + '%'
}

function pad2(n: number): string {
  return n < 10 ? '0' + n : String(n)
}

function turnTime(t: number, now: number): string {
  const d = new Date(t)
  const n = new Date(now)
  const hm = pad2(d.getHours()) + ':' + pad2(d.getMinutes())
  if (d.toDateString() === n.toDateString()) return hm
  return pad2(d.getMonth() + 1) + '-' + pad2(d.getDate()) + ' ' + hm
}

function turnDur(t: TurnUsageItem): string {
  const s = Math.max(0, Math.round((t.endAt - t.startAt) / 1000))
  if (s < 60) return s + 's'
  return Math.floor(s / 60) + 'm' + (s % 60) + 's'
}

type Schedule = {
  peak: boolean
  label: string
  nextLabel: string
  remain: string
  range: string
  nextTime: string
}

function padTime(mins: number): string {
  const m = ((mins % 1440) + 1440) % 1440
  return pad2(Math.floor(m / 60)) + ':' + pad2(m % 60)
}

function fmtRemain(ms: number): string {
  const totalMin = Math.max(1, Math.ceil(ms / 60000))
  if (totalMin < 60) return totalMin + ' 分钟'
  const h = Math.floor(totalMin / 60)
  const m = totalMin % 60
  if (h < 24) return h + ' 小时' + (m ? ' ' + m + ' 分钟' : '')
  const d = Math.floor(h / 24)
  const hh = h % 24
  return d + ' 天' + (hh ? ' ' + hh + ' 小时' : '')
}

/** DeepSeek 官方峰谷时段：工作日 09:00–12:00、14:00–18:00 高峰，其余空闲（半价）。 */
function scheduleAt(now: number): Schedule {
  const d = new Date(now)
  const day = d.getDay()
  const weekday = day >= 1 && day <= 5
  const mins = d.getHours() * 60 + d.getMinutes() + d.getSeconds() / 60
  const at = (dayOffset: number, m: number): number => {
    const x = new Date(now)
    x.setHours(0, 0, 0, 0)
    x.setDate(x.getDate() + dayOffset)
    x.setMinutes(m)
    return x.getTime()
  }
  let peak = false
  let startM = 0
  let endM = 0
  let nextM = 0
  let range = ''
  let nextTime = ''
  if (weekday && mins >= 540 && mins < 720) {
    peak = true
    startM = 540
    endM = 720
    range = '09:00–12:00'
    nextTime = '12:00'
  } else if (weekday && mins >= 840 && mins < 1080) {
    peak = true
    startM = 840
    endM = 1080
    range = '14:00–18:00'
    nextTime = '18:00'
  } else if (weekday && mins < 540) {
    startM = 1080
    endM = 540
    range = '18:00–09:00'
    nextTime = '09:00'
  } else if (weekday && mins >= 720 && mins < 840) {
    startM = 720
    endM = 840
    range = '12:00–14:00'
    nextTime = '14:00'
  } else if (weekday) {
    startM = 1080
    endM = 540
    range = '18:00–09:00'
    nextTime = day === 5 ? '周一 09:00' : '09:00'
  } else {
    startM = 0
    endM = 540
    range = '周末全天'
    nextTime = '周一 09:00'
  }
  let nextAt: number
  if (peak) {
    nextAt = at(0, endM)
  } else if (weekday && mins < 540) {
    nextAt = at(0, 540)
  } else if (weekday && mins >= 720 && mins < 840) {
    nextAt = at(0, 840)
  } else if (weekday && mins >= 1080) {
    nextAt = at(day === 5 ? 3 : 1, 540)
  } else {
    // 周末：到下周一 09:00
    const daysToMon = day === 6 ? 2 : 1
    nextAt = at(daysToMon, 540)
  }
  void startM
  void nextM
  return {
    peak,
    label: peak ? '高峰' : '平价',
    nextLabel: peak ? '平价' : '高峰',
    remain: fmtRemain(Math.max(0, nextAt - now)),
    range,
    nextTime
  }
}

function PriceBar({ now }: { now: number }) {
  const s = scheduleAt(now)
  const segs: { n: number; peak: boolean }[] = [
    { n: 5, peak: false },
    { n: 2, peak: true },
    { n: 1, peak: false },
    { n: 2, peak: true },
    { n: 3, peak: false }
  ]
  return (
    <Stack gap="xs">
      <Row justify="between" align="center">
        <Text size="sm" weight="medium" tone={s.peak ? 'warning' : 'accent'}>
          {s.label} · {s.remain}后进入{s.nextLabel}
        </Text>
        <Text size="xs" muted>
          {s.range} → {s.nextTime}
        </Text>
      </Row>
      <Row gap="none" align="center">
        {segs.map((g, i) => (
          <Text key={i} size="sm" tone={g.peak ? 'warning' : 'accent'}>
            {'█'.repeat(g.n)}
          </Text>
        ))}
      </Row>
      <Text size="xs" muted>
        高峰 工作日 09:00–12:00、14:00–18:00（橙）；其余平价（蓝）
      </Text>
    </Stack>
  )
}

function toneOf(state: string): 'accent' | 'success' | 'neutral' | 'warning' {
  if (state === 'working') return 'accent'
  if (state === 'done') return 'success'
  if (state === 'permission' || state === 'blocked') return 'warning'
  return 'neutral'
}

function isDeepSeekBot(b: BotUsageItem): boolean {
  return /deepseek|dsh/i.test(b.agent) || /deepseek|flash/i.test(b.model)
}

function BalanceText({ snap, b }: { snap: UsageSnapshot; b: BotUsageItem }) {
  if (!snap.balance || snap.balance.error || !isDeepSeekBot(b)) {
    return <Text size="xs" muted>剩余 —</Text>
  }
  return (
    <Text size="xs" muted>
      剩余 ¥{snap.balance.balance.toFixed(2)}
    </Text>
  )
}

function BotTurns({ b, snap }: { b: BotUsageItem; snap: UsageSnapshot }) {
  const turns = b.turns
  if (!turns.length) return null
  const q = (read(queries)[b.id] || '').trim().toLowerCase()
  const rows = turns
    .map((t) => {
      const time = turnTime(t.endAt, snap.at)
      const dur = turnDur(t)
      const tokens = tok(t.usage.total)
      const cost = money(t.usage.cost)
      return { key: t.id, raw: (time + ' ' + dur + ' ' + tokens + ' ' + cost).toLowerCase(), cells: { time, dur, tokens, cost } }
    })
    .filter((r) => !q || r.raw.includes(q))
    .map((r) => ({ key: r.key, cells: r.cells }))
  return (
    <Collapsible title={'全部轮次明细（' + turns.length + ' 轮）'}>
      <Stack gap="xs">
        <Input
          label="筛选"
          labelHidden
          value={read(queries)[b.id] || ''}
          onChange={(v) => update(queries, (prev) => ({ ...prev, [b.id]: v }))}
          placeholder="按时间 / 金额筛选"
        />
        <Table
          label={b.name + ' 轮次明细'}
          maxHeight="lg"
          columns={[
            { key: 'time', label: '时间', width: 'auto' },
            { key: 'dur', label: '耗时', width: 'auto' },
            { key: 'tokens', label: 'tokens', width: 'auto' },
            { key: 'cost', label: '费用', width: 'auto' }
          ]}
          rows={rows}
          emptyText="没有匹配的轮次"
        />
      </Stack>
    </Collapsible>
  )
}

function BotCard({ b, snap }: { b: BotUsageItem; snap: UsageSnapshot }) {
  const latest = b.turns[0]
  const desc = [b.agent, b.model, speedText(b.speed)].filter((x) => x && x !== '—').join(' · ')
  return (
    <Stack gap="xs">
      {isDeepSeekBot(b) && snap.barSrc ? (
        <Box paddingX="md">
          <Row gap="xs" align="center" width="100%" wrap={false}>
            <Box width="50%">
              <Stack gap="none">
                <Row gap="none" align="center" wrap={false} width="100%">
                  <Box width={(Math.round(snap.barPct) + '%') as any} height={12} shrink={false} />
                  <Text size="xs" muted>▼</Text>
                </Row>
                <Image src={snap.barSrc} alt={snap.barAlt} size="full" fit="contain" />
              </Stack>
            </Box>
            <Box grow>
              <Row justify="end">
                <Text size="xs" weight="semibold" tone={snap.barPeak ? 'warning' : 'accent'}>
                  {snap.barText}
                </Text>
              </Row>
            </Box>
          </Row>
        </Box>
      ) : null}
      <Card>
      <Stack gap="xs">

        <Row justify="between" align="center">
          <Text weight="semibold">{b.name}</Text>
          <BalanceText snap={snap} b={b} />
          <Badge tone={toneOf(b.state)}>{b.running ? 'working' : b.state}</Badge>
        </Row>
        <Text size="xs" muted>{desc}</Text>
        {b.session.total > 0 || b.today.cost != null ? (
          <KeyValue
            items={[
              { label: '今日', value: tok(b.today.total) + ' · ' + money(b.today.cost) + ' · 命中 ' + hitText(b.today) },
              { label: '累计', value: tok(b.session.total) + ' · ' + money(b.session.cost) + ' · 命中 ' + hitText(b.session) }
            ]}
          />
        ) : null}
        {latest ? (
          <Row justify="between">
            <Text size="xs" muted>最近一轮 · 命中 {hitText(latest.usage)}</Text>
            <Text size="xs">
              {turnTime(latest.endAt, snap.at)} · {turnDur(latest)} · {money(latest.usage.cost)}
            </Text>
          </Row>
        ) : null}
        {b.note ? <Text size="xs" muted>{b.note}</Text> : null}
        <BotTurns b={b} snap={snap} />
      </Stack>
      </Card>
    </Stack>
  )
}

export default function Panel() {
  const snap = read(snapshot)
  const err = read(errorText)
  if (!snap) {
    return (
      <Stack gap="sm">
        <Heading level={3}>Bot 用量</Heading>
        <Text size="xs" muted>{err || '正在读取…'}</Text>
      </Stack>
    )
  }
  return (
    <Stack gap="sm">
      <Row justify="between" align="center">
        <Heading level={3}>Bot 用量</Heading>
        <Text size="xs" muted>北京时间 {pad2(new Date(snap.at).getHours())}:{pad2(new Date(snap.at).getMinutes())}</Text>
      </Row>
      {err ? <Text size="xs" tone="danger">{err}</Text> : null}
      <Stack gap="sm">
        {snap.bots.map((b) => (
          <BotCard key={b.id} b={b} snap={snap} />
        ))}
      </Stack>
    </Stack>
  )
}
