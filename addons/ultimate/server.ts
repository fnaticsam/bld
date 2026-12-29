import { execFile } from 'node:child_process'
import { existsSync, readFileSync, realpathSync } from 'node:fs'
import { homedir } from 'node:os'
import { join } from 'node:path'
import { BACKGROUND_CONTEXT } from '@earendil-works/chord/context'
import type { Context } from '@earendil-works/chord/context'
import {
  defineExtension,
  defineTool,
  LiveDoc,
  ROOT_CONVERSATION_ID,
} from '@earendil-works/pi-durable'
import type { ConversationId, SubmissionRecord } from '@earendil-works/pi-durable'
import { obj, opt, str } from '@earendil-works/pi-schema'
import type { ExtensionHost } from '@ultimate/server/extensions.ts'
import { Thread } from '@ultimate/extensions/conversations/api.ts'
import { PauseApi } from '@ultimate/extensions/pause/api.ts'
import { Standing, SubagentsApi } from '@ultimate/extensions/subagents/api.ts'
import { onCommit } from '@ultimate/lib/commits.ts'
import { ignoring, inProcess, isMissing, overshadowed } from '@ultimate/lib/errors.shared.ts'
import { projectDecision } from '@ultimate/lib/project-setup.ts'
import { safeToRerun } from '@ultimate/lib/replay.ts'

type Collected = {
  messages: {
    entry: {
      id: string
      from: string | null
      sender: string
      text: string
      note: string | null
      writer: string | null
    }
    text: string
  }[]
}

const bldHome = process.env.BLD_HOME || join(homedir(), '.bld')
const program = join(bldHome, 'program/bld')
const requestPrefix = 'bld:'
const unseen = new Set<string>()
let installedAsLane = false

const bldAsDirectChild = (args: string[], input = '') =>
  new Promise<string>((resolve, reject) => {
    const options = { timeout: 30_000, maxBuffer: 16 * 1024 * 1024 }
    const child = execFile(program, args, options, (error, stdout, stderr) =>
      error
        ? reject(new Error(stderr.trim().slice(-2000) || 'bld gave no answer. Run: bld check'))
        : resolve(stdout.trim()),
    )
    child.stdin?.on('error', overshadowed)
    child.stdin?.end(input)
  })

function isLane({ projectRoot, userHome }: ExtensionHost) {
  if (projectDecision(projectRoot, userHome) === false) return false
  const path = join(bldHome, 'settings.json')
  try {
    const { ultimate = [] } = JSON.parse(readFileSync(path, 'utf8')) as { ultimate?: string[] }
    return ultimate.some(
      (folder) => existsSync(folder) && realpathSync(folder) === realpathSync(projectRoot),
    )
  } catch (error) {
    return ignoring(isMissing)(error) ?? false
  }
}

const isPaused = (host: ExtensionHost) => host.want(PauseApi)?.paused() === true

async function record(host: ExtensionHost, id: string, { status, entry }: SubmissionRecord) {
  const inChatButUnseenUntilPlay = status === 'placed' && isPaused(host)
  if (status === 'queued' || inChatButUnseenUntilPlay) {
    unseen.add(id)
    await bldAsDirectChild(['taken', id])
  } else {
    unseen.delete(id)
    await bldAsDirectChild(['taken', id, entry === undefined ? 'removed' : 'read'])
  }
}

async function collect(host: ExtensionHost) {
  const { messages } = JSON.parse(await bldAsDirectChild(['collect'])) as Collected
  if (!messages.length) return
  const lead = await host.need(SubagentsApi).standing('ultimate', BACKGROUND_CONTEXT)
  const conversation = await host.harness().conversation(lead, BACKGROUND_CONTEXT)
  if (!conversation) throw new Error('This project has no @ultimate yet')
  for (const { entry, text } of messages) {
    const submission = await conversation.submit(
      {
        type: 'input',
        content: text,
        whenBusy: 'steer',
        onAbort: 'keep',
        requestId: requestPrefix + entry.id,
        entry: { kind: 'bld.message', data: entry },
      },
      BACKGROUND_CONTEXT,
    )
    await record(host, entry.id, await submission.status(BACKGROUND_CONTEXT))
  }
}

async function state(host: ExtensionHost) {
  if (!installedAsLane) return null
  if (isPaused(host)) return 'paused'
  const standing = await host.harness().snapshot(Standing, ROOT_CONVERSATION_ID, BACKGROUND_CONTEXT)
  const lead = standing?.ultimate
  if (lead === undefined) return 'idle'
  return (await host.harness().snapshot(LiveDoc, lead, BACKGROUND_CONTEXT))?.run ? 'busy' : 'idle'
}

async function onlyTheLeadAgent(host: ExtensionHost, caller: ConversationId, ctx: Context) {
  const standing = await host.harness().snapshot(Standing, ROOT_CONVERSATION_ID, ctx)
  const actsFor = (await host.harness().snapshot(Thread, caller, ctx))?.root ?? caller
  if (standing?.ultimate !== actsFor)
    throw new Error(
      'Only @ultimate writes to other lanes. Message @ultimate and ask it to send this.',
    )
}

export const reloadOnSettings = true

export const actions = {
  async collect(_args: unknown, { host }: { host: ExtensionHost }) {
    if (isLane(host) !== installedAsLane)
      inProcess('the next call compares again', host.reloadExtensions())
    else if (installedAsLane) await collect(host)
    return state(host)
  },
  state: (_args: unknown, { host }: { host: ExtensionHost }) => state(host),
}

export default function bld(host: ExtensionHost) {
  installedAsLane = isLane(host)
  if (!installedAsLane) return defineExtension({ name: 'bld' })
  host.onOpen(async (opened) => {
    const stop = onCommit(host.harness(), ({ changes }) => {
      for (const change of changes) {
        if (change.type !== 'submission' || !change.value.requestId?.startsWith(requestPrefix))
          continue
        const id = change.value.requestId.slice(requestPrefix.length)
        if (change.value.status === 'placed' || unseen.has(id))
          inProcess(
            'the next collect returns a message until it is recorded as read',
            record(host, id, change.value),
          )
      }
    })
    opened.defer(stop)
    inProcess('Ultimate collects again whenever it starts', collect(host))
    const lead = host.need(SubagentsApi).standing('ultimate', BACKGROUND_CONTEXT)
    inProcess('Ultimate itself makes this chat only when somebody opens it', lead)
  })
  return defineExtension({
    name: 'bld',
    tools: [
      defineTool({
        name: 'lane_message',
        description:
          'Send a text to another lane: a coding agent on this computer outside this Ultimate, such as a Claude Code or Codex session or another project. It arrives as a message from this lane, never as the user. A message from a lane names its sender and its id; to answer it, send to that sender with its id as reply_to. An answer comes later as a message of its own, so do not wait for it. Never put a password, key or other secret into it; say where it is kept.',
        parameters: obj({
          to: str({ minLength: 1, description: 'The name of the lane' }),
          text: str({ minLength: 1, description: 'What to say' }),
          reply_to: opt(str({ minLength: 1, description: 'The id of the message this answers' })),
        }),
        ...safeToRerun('bld stores one message for one call and gives a rerun the same one'),
        async execute({ to, text, reply_to }, api, ctx) {
          await onlyTheLeadAgent(host, api.conversationId, ctx)
          const key = `${api.taskId}:${api.callId}`
          const sent = await bldAsDirectChild(
            ['lane-message'],
            JSON.stringify({ to, text, reply_to, key }),
          )
          return { output: [{ type: 'text', text: sent }] }
        },
      }),
    ],
  })
}
