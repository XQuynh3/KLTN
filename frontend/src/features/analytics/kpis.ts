export const kpis = [
 ['Gross Positive Sales Value', 'Sum of quantity × unit price for non-C invoices with positive quantity and price.'],
 ['Cancellation Value', 'Sum of absolute transaction value for C-prefixed invoices with negative quantity and positive price.'],
 ['Net Transaction Value', 'Signed sum of quantity × unit price for every row with positive price.'],
 ['Units Sold', 'Positive units on eligible non-cancellation purchase lines.'],
 ['Sales Invoice Count', 'Distinct invoices containing at least one eligible purchase line.'],
 ['Identifiable Purchasing Customers', 'Distinct known customers on eligible purchase lines; missing IDs are excluded.'],
 ['Product Contribution', 'Product gross positive sales divided by gross positive sales within the same reporting scope.'],
 ['Country Contribution', 'Country gross positive sales divided by gross positive sales within the same reporting scope.'],
]
