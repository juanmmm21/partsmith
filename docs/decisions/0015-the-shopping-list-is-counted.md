# 0015. The shopping list is counted, and prices are only quoted

## Context

A project named its offers by hand, and nobody compared them with what it needs. A list with four screws for a part that takes eight looked finished.

## Decision

**What is needed comes from the project.** Components are counted by unit, screws by fastener with their nuts or inserts and their hex key, wire in metres by gauge and colour, filament from the parts that exist, and tools from the assembly steps. None of it is written down, so a change of servo changes the list.

**Each need has a name, and offers use it.** `covers` says what one pack brings: pieces, metres or grams. An assortment covers several needs. With that, partsmith works out how many packs to order. If two offers cover the same need, the first is bought and the second is the alternative, unless `buy` says otherwise.

**A cable that comes with its component is not bought.** A wire with an `attached` end, and the plug on it, are part of the component.

**partsmith does not look for prices.** It has no network. Whoever has it writes the shop, the page, the price and the day. A price older than 30 days is marked, and one with a date in the future is a warning.

**The total says what it is.** One per currency, without converting, and next to it what it does not count: shipping, supports and failed prints, solder, and the plastic of the bodies without a part. If something is missing, it is the cost so far.

**What the person has is taken off** with `owned`, and a budget is a goal with `measure: cost`.

## Alternatives

- **Match offers by their title.** It fails with every shop that writes "Servo SG90 9g x2".
- **Pick the cheapest combination of offers.** It ignores shipping, which often decides, and hides the choice from the person.
- **Fetch the pages.** Each shop is different, many refuse robots, and a price read wrongly is worse than none.

## Consequences

- `pack` is gone from the offers: `covers` says the same and more.
- The shopping stage counts as checked once there is an offer or something owned. Before that, the list can already be read.
- Not checked: that the page sells what the offer says, and whether it is in stock.
