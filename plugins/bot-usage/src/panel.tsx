import {
  atom,
  Badge,
  Card,
  Collapsible,
  Heading,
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
              { label: '今日', value: tok(b.today.total) + ' · ' + money(b.today.cost) },
              { label: '累计', value: tok(b.session.total) + ' · ' + money(b.session.cost) }
            ]}
          />
        ) : null}
        {latest ? (
          <Row justify="between">
            <Text size="xs" muted>最近一轮</Text>
            <Text size="xs">
              {turnTime(latest.endAt, snap.at)} · {turnDur(latest)} · {money(latest.usage.cost)}
            </Text>
          </Row>
        ) : null}
        {b.note ? <Text size="xs" muted>{b.note}</Text> : null}
        <BotTurns b={b} snap={snap} />
      </Stack>
    </Card>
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
        <Badge tone={snap.peak ? 'warning' : 'success'}>{snap.peak ? '高峰' : '空闲'}</Badge>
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
