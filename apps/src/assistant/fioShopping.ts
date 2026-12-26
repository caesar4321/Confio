// Keep the store in the visible message. Without a named store Fío compares across stores.
export function shoppingOptions(br: boolean) {
  const stores = [br ? 'Mercado Livre' : 'Mercado Libre', 'Amazon', 'Temu'];
  return [
    {label: br ? 'Comparar preços' : 'Comparar precios',
      prefix: br ? 'Fío, compare preços em lojas online para: ' : 'Fío, compara precios en tiendas en línea para: '},
    ...stores.map(label => ({
      label,
      prefix: br ? `Fío, procure ${label === 'Amazon' || label === 'Temu' ? 'na' : 'no'} ${label} para eu comprar: ` : `Fío, busca en ${label} para comprar: `,
    })),
  ];
}

export function shoppingDraft(text: string, br: boolean) {
  const options = shoppingOptions(br);
  const selected = options.find(option => text.startsWith(option.prefix.trimEnd()));
  if (!selected) return null; // A manually rewritten request is ordinary chat.
  const product = text.slice(selected.prefix.trimEnd().length).trimStart();
  return {options, selected, product};
}
