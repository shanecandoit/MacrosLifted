const valid = [];
for (const order of orders) {
  if (isValid(order)) {
    valid.push(order);
  }
}
