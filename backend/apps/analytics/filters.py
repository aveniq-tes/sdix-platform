from datetime import date, datetime, time, timedelta

from django.utils import timezone

from .definitions import (
    DEFAULT_RANGE_DAYS,
    GRANULARITIES,
    MAX_RANGE_DAYS,
    MAX_REPORT_BUCKETS,
)


class AnalyticsFilterError(ValueError):
    """Raised when an analytics filter cannot be satisfied safely."""


def resolve_date_range(start, end, *, granularity="day", today=None):
    if granularity not in GRANULARITIES:
        raise AnalyticsFilterError("Choose a valid reporting interval.")

    today = today or timezone.localdate()
    start_date = start
    end_date = end

    if start_date is not None and not isinstance(start_date, date):
        raise AnalyticsFilterError("Enter a valid start date.")
    if end_date is not None and not isinstance(end_date, date):
        raise AnalyticsFilterError("Enter a valid end date.")

    end_date = end_date or today
    if end_date > today:
        raise AnalyticsFilterError("The end date cannot be in the future.")

    if start_date is None:
        start_date = end_date - timedelta(days=DEFAULT_RANGE_DAYS - 1)

    if start_date > end_date:
        raise AnalyticsFilterError("The start date must not be after the end date.")

    if (end_date - start_date).days + 1 > MAX_RANGE_DAYS:
        raise AnalyticsFilterError(
            f"Choose a date range of at most {MAX_RANGE_DAYS} days."
        )

    if len(report_buckets(start_date, end_date, granularity)) > MAX_REPORT_BUCKETS:
        raise AnalyticsFilterError(
            f"Choose filters that produce at most {MAX_REPORT_BUCKETS} buckets."
        )

    return start_date, end_date


def datetime_bounds(start_date, end_date):
    current_tz = timezone.get_current_timezone()
    start = timezone.make_aware(datetime.combine(start_date, time.min), current_tz)
    end = timezone.make_aware(
        datetime.combine(end_date + timedelta(days=1), time.min), current_tz
    )
    return start, end


def bucket_start(value, granularity):
    if granularity == "week":
        return value - timedelta(days=value.weekday())
    if granularity == "month":
        return value.replace(day=1)
    return value


def next_bucket(value, granularity):
    if granularity == "week":
        return value + timedelta(days=7)
    if granularity == "month":
        if value.month == 12:
            return date(value.year + 1, 1, 1)
        return date(value.year, value.month + 1, 1)
    return value + timedelta(days=1)


def report_buckets(start_date, end_date, granularity):
    current = bucket_start(start_date, granularity)
    last = bucket_start(end_date, granularity)
    buckets = []
    while current <= last:
        buckets.append(current)
        current = next_bucket(current, granularity)
    return buckets


def bucket_label(value, granularity):
    if granularity == "month":
        return value.strftime("%b %Y")
    if granularity == "week":
        return f"Week of {value.strftime('%b %d, %Y')}"
    return value.strftime("%b %d, %Y")
