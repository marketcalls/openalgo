import { agentQueryKeys, type ChatChannel } from '@/api/agent'

export const APP_NAME: Record<ChatChannel['kind'], string> = {
  telegram: 'Telegram',
  whatsapp: 'WhatsApp',
  slack: 'Slack',
  discord: 'Discord',
}

export const CHANNELS = { queryKey: agentQueryKeys.channels(), exact: true }
