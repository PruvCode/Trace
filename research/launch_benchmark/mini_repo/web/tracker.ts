export function formatEta(minutes: number): string {
  return minutes < 60 ? `${minutes} min` : `${Math.floor(minutes / 60)} h`;
}

export class Tracker {
  private delivered = new Set<string>();

  markDelivered(id: string): void {
    this.delivered.add(id);
  }

  finishAll(ids: string[]): void {
    ids.forEach((id) => this.markDelivered(id));
  }
}
