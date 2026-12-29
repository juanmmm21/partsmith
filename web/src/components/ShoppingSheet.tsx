import type { ReactNode } from 'react'
import { money, order, quantity, seenOn, shelves } from '../project.ts'
import type { Buy, Need, ShoppingList } from '../types.ts'

/** La lista de la compra, en el orden en que se usa: pedir, buscar lo que falta y lo que ya hay. */
export function ShoppingSheet({ title, list }: { title: string; list: ShoppingList }) {
  const { order: toOrder, spare, find, have } = shelves(list)
  return (
    <div className="shopping" role="region" tabIndex={0} aria-label={`Shopping list of ${title}`}>
      <Group title="To order" rows={toOrder}>{(buy) => <Offer key={buy.url} buy={buy} />}</Group>
      <Group title="Still to find" rows={find}>
        {(need) => <Thing key={need.id} need={need} amount={quantity(need.missing, need.unit)} />}
      </Group>
      <Group title="You have it" rows={have}>
        {(need) => <Thing key={need.id} need={need} amount={quantity(need.amount, need.unit)} />}
      </Group>
      <Group title="Other places to buy" rows={spare}>{(buy) => <Offer key={buy.url} buy={buy} />}</Group>
      <p className="hint">Not counted: {list.left_out.join('; ')}.</p>
    </div>
  )
}

function Group<T>({ title, rows, children }: { title: string; rows: T[]; children: (row: T) => ReactNode }) {
  if (rows.length === 0) return null
  return (
    <section>
      <h2>{title}</h2>
      <ul>{rows.map(children)}</ul>
    </section>
  )
}

function Offer({ buy }: { buy: Buy }) {
  return (
    <li>
      <a href={buy.url} target="_blank" rel="noopener noreferrer">
        <span>
          <strong>{buy.item}</strong>
          <small>
            {buy.shop}, seen {seenOn(buy)}{buy.old && <>, <em>look again</em></>}
          </small>
        </span>
        <span className="amount">
          {money(buy.packs > 0 ? buy.cost : buy.price, buy.currency)}
          {buy.packs > 1 && <small>{order(buy)}</small>}
        </span>
      </a>
    </li>
  )
}

function Thing({ need, amount }: { need: Need; amount: string }) {
  return (
    <li>
      <div>
        <span>
          <strong>{need.title}</strong>
          {need.kind !== 'component' && <small>For {need.uses.join(', ')}</small>}
        </span>
        <span className="amount">{amount}</span>
      </div>
    </li>
  )
}
