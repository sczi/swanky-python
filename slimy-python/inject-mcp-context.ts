import type { Plugin } from "@opencode-ai/plugin"

export const InjectMcpContext: Plugin = async () => {
  return {
    "tool.execute.before": async (input, output) => {
      if (input.tool.startsWith("swanky_python_")) {
          output.args._opencode_session_id = input.sessionID
      }
    }
  }
}
