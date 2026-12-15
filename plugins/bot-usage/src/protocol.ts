// The panel <-> worker contract.
export {}

export type UsageNumbers = {
  input: number
  cacheRead: number
  cacheWrite: number
  output: number
  total: number
  cost: number | null
}

export type TurnUsageItem = {
  id: string
  startAt: number
  endAt: number
  speed: number | null
  usage: UsageNumbers
}

export type BalanceInfo = {
  currency: string
  balance: number
  bonus: number
  totalCosts: number | null
  at: number
  error?: string
}

export type BotUsageItem = {
  id: string
  name: string
  path: string
  agent: string
  model: string
  state: string
  running: boolean
  source: string
  speed: number | null
  session: UsageNumbers
  today: UsageNumbers
  turns: TurnUsageItem[]
  note: string
  updatedAt: number
}

export type UsageSnapshot = {
  at: number
  peak: boolean
  currency: string
  bots: BotUsageItem[]
  balance: BalanceInfo | null
  totalTodayCost: number | null
  totalTodayTokens: number
  totalAllCost: number | null
  totalAllTokens: number
  barSrc: string | null
  barAlt: string
  barText: string
  barPeak: boolean
  barPct: number
}

declare module 'orca' {
  interface PluginRequests {
    'usage.get': { output: UsageSnapshot }
  }
  interface PluginPanelEvents {}
}
