import { useEffect, useState } from 'react'
import { useWebSocketTester } from '@/hooks/useWebSocketTester'
import { showToast } from '@/utils/toast'
import { ConnectionPanel } from './ConnectionPanel'
import { MessageComposer } from './MessageComposer'
import { MessageLog } from './MessageLog'

interface WebSocketTesterPanelProps {
  apiKey?: string
  initialMessage?: string
}

export function WebSocketTesterPanel({ apiKey, initialMessage }: WebSocketTesterPanelProps) {
  const [messageBody, setMessageBody] = useState('')

  // Update message body when initialMessage changes
  useEffect(() => {
    if (initialMessage) {
      setMessageBody(initialMessage)
    }
  }, [initialMessage])

  const {
    isConnected,
    isConnecting,
    isAuthenticated,
    wsUrl,
    error,
    connect,
    disconnect,
    sendMessage,
    messages,
    clearMessages,
    exportMessages,
    ping,
    lastLatency,
    averageLatency,
    autoReconnect,
    setAutoReconnect,
  } = useWebSocketTester(apiKey)

  const handleSendMessage = (message: string) => {
    const success = sendMessage(message)
    if (success) {
      showToast.success('Message sent')
    }
  }

  // From 1024 the connection and composer take a 448 column beside the log;
  // below that they stack, the composer above the log.
  return (
    <div className="flex h-full w-full max-lg:flex-col max-lg:overflow-y-auto">
      {/* Left Panel - Connection and Composer */}
      <div className="flex shrink-0 flex-col border-line bg-surface [--tw-border-style:var(--rule-style)] lg:w-[448px] lg:border-r max-lg:border-b">
        {/* Connection Panel */}
        <ConnectionPanel
          isConnected={isConnected}
          isConnecting={isConnecting}
          isAuthenticated={isAuthenticated}
          wsUrl={wsUrl}
          lastLatency={lastLatency}
          averageLatency={averageLatency}
          autoReconnect={autoReconnect}
          onConnect={connect}
          onDisconnect={disconnect}
          onAutoReconnectChange={setAutoReconnect}
          onPing={ping}
        />

        {/* Error Display */}
        {error && (
          <div className="border-b border-line bg-loss-soft px-4 py-2 text-xs text-loss [--tw-border-style:var(--rule-style)] max-xl:px-3">
            {error}
          </div>
        )}

        {/* Message Composer */}
        <div className="min-h-0 flex-1 max-lg:h-[360px] max-lg:flex-none">
          <MessageComposer
            value={messageBody}
            onChange={setMessageBody}
            onSend={handleSendMessage}
            disabled={!isAuthenticated}
            apiKey={apiKey}
          />
        </div>
      </div>

      {/* Right Panel - Message Log */}
      <div className="min-w-0 flex-1 max-lg:min-h-[480px]">
        <MessageLog messages={messages} onClear={clearMessages} onExport={exportMessages} />
      </div>
    </div>
  )
}
