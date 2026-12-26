"""Pure data builders for the Streamlit portfolio page."""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from datetime import date
from statistics import linear_regression

import pandas as pd

import market
from snapshots import AssetSpec, Portfolio, Snapshot, SnapshotError


def whole(amount: float | None) -> int | None:
    """Round half away from zero for whole-unit table display."""
    if amount is None:
        return None
    magnitude = math.floor(abs(amount) + 0.5)
    return magnitude if amount >= 0 else -magnitude


def snapshot_month_options(snapshots: Sequence[Snapshot], today: str) -> list[str]:
    """List months through next month, retaining any later saved snapshot months."""
    today_month = date.fromisoformat(f"{today[:7]}-01")
    next_month = date(today_month.year + (today_month.month == 12), today_month.month % 12 + 1, 1)
    months = [snapshot.date[:7] for snapshot in snapshots] + [
        today_month.strftime("%Y-%m"),
        next_month.strftime("%Y-%m"),
    ]
    start = date.fromisoformat(f"{min(months)}-01")
    end = date.fromisoformat(f"{max(months)}-01")
    options = []
    current = start
    while current <= end:
        options.append(current.strftime("%Y-%m"))
        current = date(current.year + (current.month == 12), current.month % 12 + 1, 1)
    return list(reversed(options))


def previous_month_snapshot(snapshots: Sequence[Snapshot], month: str) -> Snapshot | None:
    """Return the latest snapshot in the month immediately before ``month``."""
    selected = date.fromisoformat(f"{month}-01")
    previous = date(selected.year - (selected.month == 1), selected.month - 1 or 12, 1)
    previous_month = previous.strftime("%Y-%m")
    matches = [snapshot for snapshot in snapshots if snapshot.date[:7] == previous_month]
    return max(matches, key=lambda snapshot: snapshot.date, default=None)


def build_snapshot_editor_rows(
    specs: Sequence[AssetSpec],
    snapshot: Snapshot | None,
    label_for: Callable[[AssetSpec], str],
    template: Snapshot | None = None,
) -> list[dict]:
    """Build one editable row per asset, prefilled from a snapshot or template.

    Tickered assets leave the price override blank by default, so saving units
    fetches the historical close unless the user enters an override. A template
    copies only held status and entry mode into a new snapshot's form.
    """
    source = snapshot if snapshot is not None else template
    holdings = {} if source is None else {asset.ref: asset for asset in source.assets}
    rows = []
    for spec in specs:
        holding = holdings.get(spec.key)
        held = holding is not None
        entry = "Units & price" if held and holding.value is None else "Value"
        rows.append(
            {
                "key": spec.key,
                "Asset": label_for(spec),
                "Held": held,
                "Entry": entry,
                "Value": None if snapshot is None or holding is None else holding.value,
                "Units": None if snapshot is None or holding is None else holding.units,
                "Price override": (
                    None
                    if snapshot is None or holding is None or spec.ticker is not None
                    else holding.price
                ),
            }
        )
    return rows


def holdings_from_editor(
    editor: pd.DataFrame, specs: Sequence[AssetSpec]
) -> tuple[list[dict], list[str]]:
    """Convert submitted editor rows into validated-shape holdings and row errors."""
    specs_by_key = {spec.key: spec for spec in specs}
    holdings = []
    errors = []
    for key, row in editor.iterrows():
        if not row["Held"]:
            continue
        if row["Entry"] == "Value":
            value = row["Value"]
            if pd.isna(value):
                errors.append(f"{row['Asset']}: enter a value or uncheck Held")
                continue
            holdings.append({"ref": key, "value": float(value)})
            continue

        units = row["Units"]
        if pd.isna(units):
            errors.append(f"{row['Asset']}: enter units or uncheck Held")
            continue
        holding = {"ref": key, "units": float(units)}
        price = row["Price override"]
        if not pd.isna(price):
            holding["price"] = float(price)
        elif specs_by_key[key].ticker is None:
            errors.append(f"{row['Asset']}: enter a price for units without a ticker")
            continue
        holdings.append(holding)
    return holdings, errors


def build_pie_frames(
    portfolio: Portfolio,
    snapshot: Snapshot,
    specs: Sequence[AssetSpec],
    included: set[str],
    currency: str,
) -> tuple[pd.DataFrame, pd.DataFrame] | None:
    """Build latest-snapshot totals by currency and currency/type for the pies."""
    currency_groups: dict[str, int] = {}
    type_groups: dict[str, int] = {}
    for spec in specs:
        if spec.key not in included:
            continue
        value = portfolio.value_in(snapshot, spec.key, currency)
        if value is None or abs(value) == 0:
            continue
        display_value = whole(value) or 0
        currency_groups[spec.currency] = currency_groups.get(spec.currency, 0) + display_value
        type_label = "Stock" if spec.type == "stocks" else spec.type.title()
        group = f"{spec.currency} {type_label}"
        type_groups[group] = type_groups.get(group, 0) + display_value

    if not currency_groups:
        return None

    def make_frame(groups: dict[str, int]) -> pd.DataFrame:
        frame = pd.DataFrame([{"group": group, "value": value} for group, value in groups.items()])
        total = frame["value"].sum()
        frame["pct"] = frame["value"] / total * 100 if total > 0 else 0
        frame["pct_lbl"] = frame["pct"].map(lambda value: f"{value:.1f}%")
        frame["label"] = frame["group"].astype(str) + "\n" + frame["pct_lbl"]
        return frame

    return make_frame(currency_groups), make_frame(type_groups)


def build_asset_rows(
    portfolio: Portfolio,
    specs: Sequence[AssetSpec],
    snapshots: Sequence[Snapshot],
    target: str,
    live: Snapshot | None,
    totals: dict[str, float | None],
    included: set[str],
    total_label: str,
    label_for: Callable[[AssetSpec], str],
    today_column: str,
    how_label: str,
) -> list[dict]:
    """Build the asset editor rows in display order, without rendering them."""
    total_row: dict = {"In total": None, "Asset": total_label, "How": ""}
    if live is not None:
        total_row[today_column] = whole(totals.get(today_column))
    for snapshot in snapshots:
        total_row[snapshot.date] = whole(totals[snapshot.date])

    change_row: dict = {"In total": None, "Asset": f"Change ({target})", "How": ""}
    columns = ([today_column] if live is not None else []) + [
        snapshot.date for snapshot in snapshots
    ]
    for index, column in enumerate(columns):
        previous = totals.get(columns[index + 1]) if index + 1 < len(columns) else None
        current = totals.get(column)
        change_row[column] = (
            whole(current - previous) if current is not None and previous is not None else None
        )

    rows = [change_row, total_row]
    for spec in specs:
        row = {
            "In total": spec.key in included,
            "Asset": label_for(spec),
            "How": how_label,
        }
        if live is not None:
            row[today_column] = whole(portfolio.value_in(live, spec.key, target))
        for snapshot in snapshots:
            row[snapshot.date] = whole(portfolio.value_in(snapshot, spec.key, target))
        rows.append(row)
    return rows


def build_workings_rows(
    portfolio: Portfolio,
    spec: AssetSpec,
    snapshots: Sequence[Snapshot],
    target: str,
    live: Snapshot | None,
    live_notes: Sequence[market.HoldingNote],
    fx_date: str | None,
    today_column: str,
) -> list[dict]:
    """Build one calculation row per snapshot, with Today first when available."""
    columns: list[tuple[str, Snapshot]] = [] if live is None else [(today_column, live)]
    columns += [(snapshot.date, snapshot) for snapshot in snapshots]
    notes = {note.ref: note for note in live_notes}
    rows = []
    source = spec.currency
    price_column = f"{spec.ticker} price" if spec.ticker else "Price"
    total_column = f"Total in {source}"
    rate_column = f"{source}→{target} rate"
    final_column = f"Final value in {target}"

    for when, snapshot in columns:
        holding = next((asset for asset in snapshot.assets if asset.ref == spec.key), None)
        live_view = snapshot is live
        note = notes.get(spec.key) if live_view else None
        row = {
            "Snapshot": when,
            "Units": None,
            price_column: None,
            total_column: None,
            rate_column: None,
            final_column: None,
            "Shown in table": None,
            "Note": "",
        }
        if holding is None:
            row["Note"] = "Not held"
            rows.append(row)
            continue

        row[rate_column] = snapshot.fx[source][target]
        amount = holding.resolved_value
        if holding.value is not None:
            row[total_column] = holding.value
            row["Note"] = (
                "Flat amount, carried at face value" if live_view else "Flat amount in file"
            )
        else:
            row["Units"] = holding.units
            row[price_column] = holding.price
            row[total_column] = amount

        if amount is None:
            row["Note"] = (
                note.detail
                if live_view and note is not None and note.kind == market.UNRESOLVED
                else "Units with no price"
            )
            rows.append(row)
            continue

        result = portfolio.value_in(snapshot, spec.key, target)
        row[final_column] = result
        row["Shown in table"] = whole(result)
        if live_view:
            live_details = []
            if note is not None and " on " in note.detail:
                live_details.append(f"{spec.ticker}'s close on {note.detail.rsplit(' on ', 1)[1]}")
            if source != target and fx_date is not None:
                live_details.append(f"rates as at {fx_date}")
            if live_details:
                row["Note"] = "; ".join(filter(None, [row["Note"], *live_details]))
        rows.append(row)

    return rows


def build_snapshot_type_rows(
    portfolio: Portfolio,
    snapshots: Sequence[Snapshot],
    specs: Sequence[AssetSpec],
    included: set[str],
    currency: str,
    *,
    live: Snapshot | None = None,
) -> list[dict]:
    """Group recorded snapshots and an optional complete live estimate by currency/type."""
    rows = []
    observations = [(snapshot, False) for snapshot in sorted(snapshots, key=lambda item: item.date)]
    if live is not None:
        try:
            portfolio.total_in(live, currency, only=included)
        except SnapshotError:
            pass
        else:
            observations.append((live, True))
    for snapshot, is_live in observations:
        values_by_group: dict[tuple[str, str], float] = {}
        for spec in specs:
            if spec.key not in included:
                continue
            value = portfolio.value_in(snapshot, spec.key, currency)
            if value is not None:
                group = (spec.currency, spec.type)
                values_by_group[group] = values_by_group.get(group, 0) + value
        rows.extend(
            {
                "date": "Today (live)" if is_live else snapshot.date,
                "as_of": snapshot.date,
                "status": "Live estimate" if is_live else "Recorded snapshot",
                "currency": source,
                "type": asset_type,
                "group": f"{source} {'Stock' if asset_type == 'stocks' else asset_type.title()}",
                "value": value,
            }
            for (source, asset_type), value in values_by_group.items()
        )
    return rows


def build_currency_mix_rows(
    portfolio: Portfolio,
    snapshots: Sequence[Snapshot],
    specs: Sequence[AssetSpec],
    included: set[str],
    target: str,
    *,
    live: Snapshot | None = None,
) -> list[dict]:
    """Build signed source-currency shares of each complete, nonzero net total."""
    observations = [(snapshot, False) for snapshot in sorted(snapshots, key=lambda item: item.date)]
    if live is not None:
        try:
            portfolio.total_in(live, target, only=included)
        except SnapshotError:
            pass
        else:
            observations.append((live, True))

    rows = []
    for snapshot, is_live in observations:
        try:
            total = portfolio.total_in(snapshot, target, only=included)
        except SnapshotError:
            continue
        if total == 0:
            continue

        values_by_currency = dict.fromkeys(portfolio.currencies, 0.0)
        for spec in specs:
            if spec.key not in included:
                continue
            value = portfolio.value_in(snapshot, spec.key, target)
            if value is not None:
                values_by_currency[spec.currency] += value

        date_label = "Today (live)" if is_live else snapshot.date
        rows.extend(
            {
                "date": date_label,
                "as_of": snapshot.date,
                "status": "Live estimate" if is_live else "Recorded snapshot",
                "currency": source,
                "value": value,
                "share": value / total,
                "total": total,
            }
            for source, value in values_by_currency.items()
        )
    return rows


def build_snapshot_trend_rows(totals: dict[str, float | None]) -> list[dict]:
    """Fit historical net totals against elapsed days, omitting incomplete snapshots."""
    observations = sorted((on, total) for on, total in totals.items() if total is not None)
    if len(observations) < 2:
        return []
    start = date.fromisoformat(observations[0][0])
    days = [(date.fromisoformat(on) - start).days for on, _ in observations]
    slope, intercept = linear_regression(days, [total for _, total in observations])
    return [
        {"date": on, "trend": intercept + slope * elapsed}
        for (on, _), elapsed in zip(observations, days, strict=True)
    ]


def build_currency_rows(
    currencies: Sequence[str],
    totals_by_currency: dict[str, dict[str, float | None]],
    snapshots: Sequence[Snapshot],
    live: Snapshot | None,
    today: str,
    today_column: str,
) -> list[dict]:
    """Build the all-currency total table, with its live row first."""
    rows = (
        [
            {
                "Date": f"{today} (live)",
                **{code: whole(totals_by_currency[code].get(today_column)) for code in currencies},
            }
        ]
        if live is not None
        else []
    )
    rows.extend(
        {
            "Date": snapshot.date,
            **{code: whole(totals_by_currency[code][snapshot.date]) for code in currencies},
        }
        for snapshot in snapshots
    )
    return rows
