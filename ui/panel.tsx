import {
  Button,
  Card,
  Inline,
  NumberInput,
  Page,
  RefreshButton,
  SegmentedControl,
  Select,
  Slider,
  Stack,
  StatusBadge,
  Switch,
  Text,
  Tip,
  useEffect,
  useLocalState,
  useRef,
  useToast,
} from "@neko/plugin-ui"
import type { HostedAction, PluginSurfaceProps } from "@neko/plugin-ui"

/**
 * Control panel for the yandere catgirl (猫娘病娇插件).
 *
 * One job only: show the five tiers, and give every tier its own 0-100
 * severity slider.  Everything durable lives in Python — this file only
 * renders props.state and calls the exposed actions.
 */

type TierInfo = {
  level?: number
  name?: string
  hint?: string
  weight?: number
  active?: boolean
}

type SampleLine = {
  line_id?: string
  text?: string
  translation_zh?: string
  tone?: string
  language_name?: string
  language_native?: string
  tier_name?: string
  mood_name?: string
  heat?: number
}

type LanguageOption = {
  code?: string
  name?: string
  native?: string
}

type PanelState = {
  tier?: number
  min_tier?: number
  max_tier?: number
  tier_name?: string
  tier_hint?: string
  tiers?: TierInfo[]
  weight?: number
  weight_band?: string
  min_weight?: number
  max_weight?: number
  language?: string
  default_language?: string
  languages?: LanguageOption[]
  line_count?: number
  min_count?: number
  max_count?: number
  sample?: SampleLine | null
  samples?: SampleLine[]
  library_total?: number
  auto_yandere?: boolean
  auto_mood?: string
  paused?: boolean
  pause_remaining_minutes?: number
  pause_minutes?: number
}

const TIER_FALLBACK: Record<number, string> = {
  1: "轻度·撒娇",
  2: "中度·吃醋",
  3: "重度·占有",
  4: "极限·黑化",
  5: "MAX·病娇全开",
}

const TIER_HINT_FALLBACK: Record<number, string> = {
  1: "甜、黏人、轻轻吃醋，像普通黏人猫娘，只是比普通猫娘更想独占你一点点。",
  2: "明显吃醋、委屈、赌气地追问，酸味出来了，但仍然是甜蜜的玩闹。",
  3: "温柔但不容反驳的占有宣言：只准看我、不许跑掉，压迫感来自执着。",
  4: "笑容变淡、低气压、病娇边缘：用最温柔的语气说不妙但无害的话。",
  5: "MAX 病娇全开：极端依赖、永远、一直一直，毛骨悚然又可爱，末尾常留一点撒娇。",
}

function clampWeight(value: number): number {
  if (!Number.isFinite(value)) return 0
  return Math.max(0, Math.min(100, Math.round(value)))
}

function clampCount(value: number, max: number): number {
  if (!Number.isFinite(value)) return 1
  return Math.max(1, Math.min(max, Math.round(value)))
}

function weightBand(value: number): number {
  if (value >= 75) return 4
  if (value >= 50) return 3
  if (value >= 25) return 2
  return 1
}

export default function YanderePanel(props: PluginSurfaceProps<PanelState>) {
  const { t } = props
  const toast = useToast()
  const state: PanelState = props.state || {}
  const actions: HostedAction[] = Array.isArray(props.actions) ? props.actions : []
  const tiers: TierInfo[] = Array.isArray(state.tiers) ? state.tiers : []
  const samples: SampleLine[] = Array.isArray(state.samples) ? state.samples : []

  const currentTier =
    typeof state.tier === "number" && state.tier >= 1 && state.tier <= 5 ? state.tier : 2
  const minCount = typeof state.min_count === "number" ? state.min_count : 1
  const maxCount = typeof state.max_count === "number" && state.max_count > 1 ? state.max_count : 10
  const currentCount = typeof state.line_count === "number" ? state.line_count : 1
  const paused = state.paused === true
  const pauseMinutes = typeof state.pause_minutes === "number" ? state.pause_minutes : 30
  const autoSaved = state.auto_yandere === true

  // Saved per-tier weights straight from Python state.
  const savedWeights: Record<number, number> = {}
  for (const tier of tiers) {
    const level = Number(tier.level)
    if (Number.isFinite(level)) savedWeights[level] = clampWeight(Number(tier.weight) || 0)
  }

  const [weightDrafts, setWeightDrafts] = useLocalState<Record<string, number>>(
    "yandereWeightDrafts",
    {},
  )
  const [tierDraft, setTierDraft] = useLocalState<number>("yandereTierDraft", currentTier)
  const [sampleIndex, setSampleIndex] = useLocalState<number>("yandereSampleIndex", 0)
  const [countDraft, setCountDraft] = useLocalState<number>("yandereCountDraft", currentCount)
  const [busyLanguage, setBusyLanguage] = useLocalState<boolean>("yandereBusyLanguage", false)
  const [busyCount, setBusyCount] = useLocalState<boolean>("yandereBusyCount", false)
  const [busyAuto, setBusyAuto] = useLocalState<boolean>("yandereBusyAuto", false)
  const [busyStop, setBusyStop] = useLocalState<boolean>("yandereBusyStop", false)

  const appliedWeights = useRef<Record<number, number>>({})
  const weightTimers = useRef<Record<number, number>>({})
  const appliedTier = useRef<number>(currentTier)
  const autoApplied = useRef<boolean>(autoSaved)

  const shownTier = Math.max(1, Math.min(5, Math.round(Number(tierDraft) || currentTier)))
  const currentTierInfo = tiers.find((item) => Number(item.level) === shownTier)
  const currentHint =
    currentTierInfo && typeof currentTierInfo.hint === "string" && currentTierInfo.hint
      ? currentTierInfo.hint
      : TIER_HINT_FALLBACK[shownTier] || ""

  const languages: LanguageOption[] = Array.isArray(state.languages) ? state.languages : []
  const languageOptions = languages.map((item) => {
    const code = item.code || ""
    const native = item.native || code
    const name = item.name || ""
    return {
      value: code,
      label: native && name && name !== native ? native + " · " + name : native || name || code,
    }
  })
  const currentLanguage =
    typeof state.language === "string" && state.language ? state.language : "zh"

  const tierOptions = Array.from({ length: 5 }, (_, index) => index + 1).map((level) => ({
    value: level,
    label: t("panel.tier." + level, { defaultValue: TIER_FALLBACK[level] }),
  }))

  const index = samples.length > 0 ? sampleIndex % samples.length : 0
  const sample = samples.length > 0 ? samples[index] : state.sample || null
  const stopMinutes = pauseMinutes > 0 ? pauseMinutes : 30

  function effectiveWeight(level: number): number {
    const draft = weightDrafts[String(level)]
    if (typeof draft === "number") return clampWeight(draft)
    if (typeof savedWeights[level] === "number") return savedWeights[level]
    return 50
  }

  useEffect(() => {
    if (shownTier === appliedTier.current) return
    const timer = setTimeout(() => {
      void applyTier(shownTier)
    }, 350)
    return () => clearTimeout(timer)
  }, [shownTier])

  useEffect(() => {
    return () => {
      for (const key of Object.keys(weightTimers.current)) {
        const level = Number(key)
        const timer = weightTimers.current[level]
        if (timer) clearTimeout(timer)
      }
    }
  }, [])

  async function applyTier(level: number) {
    const target = Math.max(1, Math.min(5, Math.round(level)))
    if (target === appliedTier.current) return
    const previous = appliedTier.current
    appliedTier.current = target
    try {
      await props.api.call("yandere_set_tier", { tier: target })
      await props.api.refresh()
      toast.success(t("panel.appliedTier", { defaultValue: "档位已切换。" }))
    } catch (error) {
      appliedTier.current = previous
      setTierDraft(previous)
      toast.error(t("panel.failed", { defaultValue: "调整失败，请稍后再试。" }))
    }
  }

  function pickTier(level: number) {
    setTierDraft(Math.max(1, Math.min(5, Math.round(Number(level) || 1))))
  }

  async function applyWeight(level: number, value: number) {
    const target = clampWeight(value)
    if (target === appliedWeights.current[level]) return
    const previous =
      typeof appliedWeights.current[level] === "number"
        ? appliedWeights.current[level]
        : typeof savedWeights[level] === "number"
          ? savedWeights[level]
          : 50
    appliedWeights.current[level] = target
    try {
      await props.api.call("yandere_set_weight", { tier: level, weight: target })
      await props.api.refresh()
      toast.success(t("panel.appliedWeight", { defaultValue: "进度条已保存。" }))
    } catch (error) {
      appliedWeights.current[level] = previous
      setWeightDrafts((drafts) => ({ ...drafts, [String(level)]: previous }))
      toast.error(t("panel.failed", { defaultValue: "调整失败，请稍后再试。" }))
    }
  }

  function changeWeight(level: number, value: number) {
    const target = clampWeight(Number(value) || 0)
    setWeightDrafts((drafts) => ({ ...drafts, [String(level)]: target }))
    const existing = weightTimers.current[level]
    if (existing) clearTimeout(existing)
    weightTimers.current[level] = setTimeout(() => {
      void applyWeight(level, target)
    }, 350)
  }

  async function applyLanguage(next: string) {
    const code = String(next || "")
    if (!code || code === currentLanguage || busyLanguage) return
    setBusyLanguage(true)
    try {
      await props.api.call("yandere_set_language", { language: code })
      await props.api.refresh()
      toast.success(t("panel.appliedLanguage", { defaultValue: "台词语言已更新。" }))
    } catch (error) {
      toast.error(t("panel.failed", { defaultValue: "调整失败，请稍后再试。" }))
    } finally {
      setBusyLanguage(false)
    }
  }

  async function applyCount() {
    const wanted = clampCount(Number(countDraft) || 1, maxCount)
    if (wanted === currentCount || busyCount) return
    setBusyCount(true)
    try {
      await props.api.call("yandere_set_count", { count: wanted })
      await props.api.refresh()
      toast.success(t("panel.appliedCount", { defaultValue: "每次句数已更新。" }))
    } catch (error) {
      setCountDraft(currentCount)
      toast.error(t("panel.failed", { defaultValue: "调整失败，请稍后再试。" }))
    } finally {
      setBusyCount(false)
    }
  }

  async function applyAuto(next: boolean) {
    if (busyAuto || next === autoApplied.current) return
    autoApplied.current = next
    setBusyAuto(true)
    try {
      await props.api.call("yandere_mode", { enabled: next })
      await props.api.refresh()
      toast.success(t("panel.appliedAuto", { defaultValue: "定时模式已更新。" }))
    } catch (error) {
      autoApplied.current = !next
      toast.error(t("panel.failed", { defaultValue: "调整失败，请稍后再试。" }))
    } finally {
      setBusyAuto(false)
    }
  }

  async function applyStop() {
    if (busyStop) return
    setBusyStop(true)
    try {
      if (paused) {
        await props.api.call("yandere_stop", { minutes: 0 })
        toast.success(t("panel.appliedResume", { defaultValue: "已解除暂停。" }))
      } else {
        await props.api.call("yandere_stop", { minutes: stopMinutes })
        toast.success(t("panel.appliedStop", { defaultValue: "已让猫娘安静下来。" }))
      }
      await props.api.refresh()
    } catch (error) {
      toast.error(t("panel.failed", { defaultValue: "调整失败，请稍后再试。" }))
    } finally {
      setBusyStop(false)
    }
  }

  function nextSample() {
    if (samples.length <= 1) return
    setSampleIndex((index + 1) % samples.length)
  }

  return (
    <Page
      title={t("panel.title", { defaultValue: "病娇档位" })}
      subtitle={t("panel.subtitle", { defaultValue: "五个档位，每个档位都有自己的一条 0-100 进度条。" })}
    >
      <Stack gap={12}>
        <Card title={t("panel.tierCard", { defaultValue: "档位" })}>
          <Stack gap={8}>
            <SegmentedControl
              value={shownTier}
              options={tierOptions}
              onChange={(value) => {
                pickTier(Number(value))
              }}
            />
            <Inline justify="space-between" align="center">
              <StatusBadge
                tone="info"
                label={
                  shownTier +
                  " · " +
                  t("panel.tier." + shownTier, { defaultValue: TIER_FALLBACK[shownTier] || "" })
                }
              />
              <Text>
                {t("panel.weight", { defaultValue: "力度" })} {effectiveWeight(shownTier)}%
              </Text>
            </Inline>
            <Text>{currentHint}</Text>
          </Stack>
        </Card>

        <Card title={t("panel.barsCard", { defaultValue: "每个档位的进度条" })}>
          <Stack gap={12}>
            {tiers.map((tier) => {
              const level = Number(tier.level)
              const value = effectiveWeight(level)
              const active = level === shownTier
              const band = weightBand(value)
              return (
                <Stack key={String(level)} gap={4}>
                  <Inline justify="space-between" align="center">
                    <Text>
                      {t("panel.tier." + level, { defaultValue: TIER_FALLBACK[level] || "" })}
                    </Text>
                    <Inline gap={6} align="center">
                      {active ? (
                        <StatusBadge
                          tone="success"
                          label={t("panel.active", { defaultValue: "当前档位" })}
                        />
                      ) : null}
                      <StatusBadge
                        tone={active ? "primary" : "default"}
                        label={t("panel.weightBand." + band, { defaultValue: "" })}
                      />
                      <Text>{value}%</Text>
                    </Inline>
                  </Inline>
                  <Slider
                    value={value}
                    min={0}
                    max={100}
                    step={1}
                    onChange={(next) => {
                      changeWeight(level, Number(next))
                    }}
                  />
                </Stack>
              )
            })}
            <Text>
              {t("panel.barsHint", {
                defaultValue:
                  "每条滑杆只调节自己档位内的轻重（0 = 该档最轻，100 = 该档内拉满），不会越到下一档。",
              })}
            </Text>
          </Stack>
        </Card>

        <Card title={t("panel.previewCard", { defaultValue: "这个档位会说成这样" })}>
          <Stack gap={8}>
            {sample ? (
              <Stack gap={4}>
                <Text>{sample.text}</Text>
                {sample.translation_zh ? <Text>{sample.translation_zh}</Text> : null}
                <Stack gap={4}>
                  {sample.language_name ? (
                    <StatusBadge tone="info" label={sample.language_name} />
                  ) : null}
                  {sample.mood_name ? (
                    <StatusBadge tone="default" label={sample.mood_name} />
                  ) : null}
                  {typeof sample.heat === "number" ? (
                    <StatusBadge tone="default" label={"heat " + sample.heat} />
                  ) : null}
                </Stack>
              </Stack>
            ) : (
              <Text>{t("panel.noSample", { defaultValue: "这个档位暂时没有示例。" })}</Text>
            )}
            <Button disabled={samples.length <= 1} onClick={nextSample}>
              {t("panel.nextSample", { defaultValue: "换一句看看" })}
            </Button>
          </Stack>
        </Card>

        <Card title={t("panel.languageCard", { defaultValue: "台词语言" })}>
          <Stack gap={8}>
            <Select
              value={currentLanguage}
              options={languageOptions}
              disabled={busyLanguage || languageOptions.length === 0}
              onChange={(value) => {
                void applyLanguage(String(value))
              }}
            />
            <Text>
              {currentLanguage === "mix"
                ? t("panel.mixHint", {
                    defaultValue: "混合语言：每句随机换一种（中文/日语/英语循环）。",
                  })
                : t("panel.languageHint", {
                    defaultValue:
                      "选择台词语言；也可以选「混合语言」让猫娘每句换一种语言。",
                  })}
            </Text>
          </Stack>
        </Card>

        <Card title={t("panel.countCard", { defaultValue: "每次说几句" })}>
          <Stack gap={8}>
            <NumberInput
              value={countDraft}
              min={minCount}
              max={maxCount}
              step={1}
              onChange={(value) => {
                setCountDraft(clampCount(Number(value) || 1, maxCount))
              }}
            />
            <Inline gap={8} align="center">
              <Button
                disabled={countDraft === currentCount || busyCount}
                onClick={() => {
                  void applyCount()
                }}
              >
                {t("panel.countApply", { defaultValue: "应用" })}
              </Button>
              <StatusBadge tone="default" label={currentCount + " 句"} />
            </Inline>
            <Text>
              {t("panel.countHint", {
                defaultValue: "1-10 句。定时模式与手动点播都按这个数量。",
              })}
            </Text>
          </Stack>
        </Card>

        <Card title={t("panel.autoCard", { defaultValue: "定时病娇" })}>
          <Stack gap={8}>
            <Inline justify="space-between" align="center">
              <Switch
                checked={autoSaved}
                disabled={busyAuto}
                label={t("panel.autoLabel", { defaultValue: "开启定时病娇模式" })}
                onChange={(checked) => {
                  void applyAuto(Boolean(checked))
                }}
              />
              <StatusBadge
                tone={autoSaved ? "success" : "default"}
                label={
                  autoSaved
                    ? t("panel.autoOn", { defaultValue: "已开启" })
                    : t("panel.autoOff", { defaultValue: "已关闭" })
                }
              />
            </Inline>
            <Text>
              {t("panel.autoHint", {
                defaultValue:
                  "默认关闭；开启后跟随宿主「主动搭话」，最短 5 分钟、有次数上限和免打扰时段。",
              })}
            </Text>
          </Stack>
        </Card>

        <Card title={t("panel.stopCard", { defaultValue: "安全刹车" })}>
          <Stack gap={8}>
            <Inline gap={8} align="center">
              <Button
                tone={paused ? "default" : "danger"}
                disabled={busyStop}
                onClick={() => {
                  void applyStop()
                }}
              >
                {paused
                  ? t("panel.resumeLabel", { defaultValue: "解除暂停" })
                  : t("panel.stopLabel", { defaultValue: "停一停（30 分钟）" })}
              </Button>
              {paused ? (
                <StatusBadge
                  tone="warning"
                  label={
                    t("panel.paused", { defaultValue: "停一停中" }) +
                    " · " +
                    (state.pause_remaining_minutes || 0) +
                    " " +
                    t("panel.minutesSuffix", { defaultValue: "分钟" })
                  }
                />
              ) : null}
            </Inline>
            <Text>
              {t("panel.stopHint", {
                defaultValue: "说停就停：暂停期间不会主动病娇，定时模式也会关掉。",
              })}
            </Text>
          </Stack>
        </Card>

        <Tip>
          {t("panel.boundary", {
            defaultValue:
              "所有档位都只是安全的猫娘角色扮演：没有暴力、伤害、威胁或性暗示；说停就停。",
          })}
        </Tip>

        <RefreshButton label={t("panel.refresh", { defaultValue: "刷新" })} />
      </Stack>
    </Page>
  )
}
