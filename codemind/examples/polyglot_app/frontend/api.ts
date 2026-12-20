export interface Item { id: number; name: string; price: number }

export function fetchItems(): Promise<Item[]> {
  return fetch('/api/items').then((r) => r.json()).then((b) => b.items);
}

export function fetchItem(id: number): Promise<Item> {
  return fetch(`/api/items/${id}`).then((r) => r.json());
}
