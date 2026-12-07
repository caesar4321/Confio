// History rows written before inviting was renamed still carry the old
// words ("Recompensa por referidos", "Comisiones por invitar · 3 pagos").
// Shown with the current labels: "Bono por invitar" / "Comisión por invitar".
export function inviteHistoryLabel(description?: string | null): string | null | undefined {
  if (!description) return description;
  const commissions = description.match(/^Comisiones por invitar(.*)$/);
  if (commissions) return `Comisión por invitar${commissions[1]}`;
  if (/referid/i.test(description)) {
    return /comisi/i.test(description) ? 'Comisión por invitar' : 'Bono por invitar';
  }
  return description;
}
