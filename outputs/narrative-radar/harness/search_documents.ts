/** Own tool adapter, API shape checked against Harness d743267; not installed yet. */
import type { Context } from '@deepseek-ai/cordis'
import { defineTool } from '@deepseek-ai/dsh-tools'

export const name = 'narrative-radar-text-tools'
export const inject = ['tools']
export interface Config { endpoint: string }

export function apply(ctx: Context, config: Config) {
  const endpoint = new URL(config.endpoint)
  if (endpoint.protocol !== 'http:' || endpoint.hostname !== '127.0.0.1') {
    throw new Error('Local prototype requires an explicit loopback service endpoint')
  }
  ctx.tools.register(defineTool({
    name: 'search_documents',
    description: 'Search the frozen ETF text sample. Returns full original bodies with hashes, references and cutoff exclusions. It is not a complete news panel or a trading signal.',
    parameters: {
      query: { type: 'string', required: true, description: 'Literal query, at most 100 characters' },
      platform: { type: 'string', enum: ['all', 'news', 'xueqiu', 'weibo', 'xiaohongshu'], description: 'Source platform' },
      limit: { type: 'integer', description: 'Integer from 1 to 10' },
      include_unknown_time: { type: 'boolean', description: 'Show quarantined documents with unknown publication dates, unsuitable for dated metrics' },
    },
    output: {
      schema: {
        type: 'object', additionalProperties: true,
        properties: {
          session_id: { type: 'string', required: true },
          dataset_id: { type: 'string', required: true },
          as_of: { type: 'string', required: true },
          snapshot_id: { type: 'string', required: true },
          scope_hash: { type: 'string', required: true },
          metric_eligible: { type: 'boolean', const: false, required: true },
          documents: {
            type: 'array', required: true,
            items: {
              type: 'object', additionalProperties: true,
              properties: {
                doc_id: { type: 'string', required: true },
                body: { type: 'string', required: true },
                body_hash: { type: 'string', required: true },
                url: { type: 'string', required: true },
              },
            },
          },
        },
      },
      render: (_args, value) => [{ type: 'text', text: JSON.stringify(value) }],
    },
    async execute(args, exec) {
      const response = await fetch(new URL('/search_documents', endpoint), {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(args), signal: AbortSignal.any([exec.signal, AbortSignal.timeout(15000)]),
      })
      if (!response.ok) throw new Error(`Text service returned HTTP ${response.status}`)
      return await response.json()
    },
  }))
}
