"""Demo 1 - Logic Bug: Inverted Discount Condition."""


def calculate_discount(price: float, discount: float) -> float:
    """Calculate discounted price for a given percentage.
    Bug: Condition 'discount > 100' only calculates discount if percentage is above 100%.
    Legitimate discounts (e.g. 20%) are ignored and return full price.
    """
    if discount > 100:
        return price - (price * discount / 100)
    return price


if __name__ == "__main__":
    # Test: 20% discount on $100 should be $80, but returns $100 due to inverted condition
    result = calculate_discount(100.0, 20.0)
    print(f"Price after 20% discount: {result} (Expected: 80.0)")
