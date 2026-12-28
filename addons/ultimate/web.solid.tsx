import { defineEntry } from '@earendil-works/pi-durable'
import type { TypedEntry } from '@earendil-works/pi-durable'
import { ArrowLeftRight } from '@lucide/solid'
import { Card, defineWebExtension, Fold, renderEntry } from '@/sdk/solid'

type LaneMessage = { id: string; from: string | null; sender: string }

const labels: Record<string, (from: string | null) => string> = {
  lane: (from) => `Message from the ${from}`,
  owner: () => 'Your message, sent through bld',
  owner_answer: () => 'Your answer, sent through bld',
  forwarded: (from) => (from ? `From the ${from}, forwarded by you` : 'Forwarded by you'),
}

const LaneMessageCard = renderEntry(
  defineEntry<LaneMessage>('bld.message'),
  function LaneMessageEntry(props: { entry: TypedEntry<LaneMessage> }) {
    const label = () => labels[props.entry.data.sender]?.(props.entry.data.from) ?? 'Lane message'
    const text = () => {
      const message = props.entry.model?.[0]
      if (message?.role !== 'user') return ''
      return typeof message.content === 'string'
        ? message.content
        : message.content.flatMap((part) => (part.type === 'text' ? [part.text] : [])).join('\n')
    }
    const title = () => (
      <>
        <ArrowLeftRight class="size-3 shrink-0" />
        <span class="min-w-0 truncate">{label()}</span>
      </>
    )
    return (
      <Fold
        card={props.entry.id}
        label={`Toggle lane message #${props.entry.id}`}
        summary={title()}
      >
        <Card data-lane-message={props.entry.data.id}>
          <header class="flex min-w-0 items-center gap-2 border-b border-border/60 px-3 py-2 font-mono text-[0.6875rem] text-muted-foreground">
            {title()}
          </header>
          <p class="min-w-0 px-3 py-2.5 text-[0.8125rem] leading-relaxed break-words whitespace-pre-wrap">
            {text()}
          </p>
        </Card>
      </Fold>
    )
  },
)

export default defineWebExtension({ entries: { 'bld.message': LaneMessageCard } })
