from pricepulse.domain.sizes import group_sizes


def test_group_sizes_groups_and_orders_retailer_names() -> None:
    counts = [
        ("M", 3),
        ("XS", 1),
        ("32inch", 2),
        ("28inch", 1),
        ("US8-US11", 4),
        ("5.5", 1),
        ("Age3-6M(60)", 1),
        ("13Y(160)", 2),
        ("34/36 B C", 1),
        ("One Size", 5),
        ("size 2", 1),
    ]
    assert group_sizes(counts) == [
        ("Clothing", [("XS", 1), ("M", 3)]),
        ("Waist", [("28inch", 1), ("32inch", 2)]),
        ("Shoes & socks", [("5.5", 1), ("US8-US11", 4)]),
        ("Kids", [("13Y(160)", 2)]),
        ("Baby", [("Age3-6M(60)", 1)]),
        ("Bras", [("34/36 B C", 1)]),
        ("One size", [("One Size", 5)]),
        ("Other", [("size 2", 1)]),
    ]


def test_selected_size_with_no_stock_stays_listed() -> None:
    assert group_sizes([("M", 1)], selected=["40inch"]) == [
        ("Clothing", [("M", 1)]),
        ("Waist", [("40inch", 0)]),
    ]


def test_sizes_sort_on_their_scale_not_as_text() -> None:
    names = [
        "10.0",
        "4.5",
        "XL",
        "S/M",
        "S",
        "13Y(160)",
        "3-4Y(110)",
        "3Y(100)",
        "3Y-8Y",
        "Age18-24M(90)",
        "Age0-3M(50)",
        "6M-18M",
        "40inch",
        "22inch",
        "size 10",
        "size 2",
        "size 6",
    ]
    grouped = {
        group: [name for name, _ in sizes]
        for group, sizes in group_sizes((name, 1) for name in names)
    }
    assert grouped == {
        "Clothing": ["S", "S/M", "XL"],
        "Waist": ["22inch", "40inch"],
        "Shoes & socks": ["4.5", "10.0"],
        "Kids": ["3Y-8Y", "3Y(100)", "3-4Y(110)", "13Y(160)"],
        "Baby": ["6M-18M", "Age0-3M(50)", "Age18-24M(90)"],
        "Other": ["size 2", "size 6", "size 10"],
    }
