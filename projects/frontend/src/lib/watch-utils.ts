import type { ChannelInfo } from "./api";

/** "Approve → Exercise" is usable only when the deployment has a drill channel. */
export function exerciseApproveEnabled(channel: ChannelInfo | null): boolean {
  return channel?.exercise_channel_configured === true;
}
