import { formatEta, Tracker } from "./index";

export function renderRow(id: string, minutes: number): string {
  // formatEta(minutes) returns a short label
  return `<li>${id}: ${formatEta(minutes)}</li>`;
}

export function onScan(tracker: Tracker, id: string): string {
  tracker.markDelivered(id);
  return renderRow(id, 0);
}

export function renderHeader(minutes: number): string {
  const label = formatEta(minutes);
  return `<h1>Next van in ${label}</h1>`;
}
