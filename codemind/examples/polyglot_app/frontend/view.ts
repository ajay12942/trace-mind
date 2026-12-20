import { fetchItems } from './api';

export function renderList(el: HTMLElement): Promise<void> {
  return fetchItems().then((items) => {
    el.innerHTML = items.map((i) => formatPrice(i.price)).join('<br>');
  });
}

export function formatPrice(price: number): string {
  return price.toFixed(2) + ' EUR';
}
