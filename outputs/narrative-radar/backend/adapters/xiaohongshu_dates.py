"""Calendar dates from visible XHS text, with explicit observation/inference provenance."""
from datetime import date, timedelta, timezone
import re

from backend.domain.schemas import parse_aware


BEIJING = timezone(timedelta(hours=8))


def resolve_display_date(raw, reference_at, kind, rule=None, adjudicated_at=None):
    """Never turn a day into an exact timestamp or a note edit into publication.

    rule is a host-reviewed, versioned evidence record, not model instructions.
    Reference is the date of the ORIGINAL observation, not today's reprocessing date.
    """
    ref = parse_aware(reference_at).astimezone(BEIJING)
    review = parse_aware(adjudicated_at or reference_at)
    if review < parse_aware(reference_at):
        raise ValueError('Date review predates source capture')
    if kind not in {'note', 'comment'}:
        raise ValueError('Expected note or comment')
    raw = raw if isinstance(raw, str) else ''
    edited = bool(re.match(r'^\s*编辑于', raw))
    explicit_publication = bool(re.match(r'^\s*(?:发布于|发表于)', raw))
    event = ('edited' if edited else 'commented' if kind == 'comment'
             else 'published' if explicit_publication else 'note_date_unmarked')
    result = {
        'date_raw': raw, 'date_event_kind': event,
        'date_role_basis': ('explicit_edit_label' if edited else 'comment_row'
                            if kind == 'comment' else 'explicit_publish_label'
                            if explicit_publication else 'unmarked_note_detail_date'),
        'displayed_date': None, 'published_date': None, 'edited_date': None,
        'commented_date': None, 'published_at': None, 'edited_at': None,
        'commented_at': None, 'date_precision': 'unknown', 'date_year_basis': 'unknown',
        'date_rule_id': None, 'date_status': 'unresolved',
        'date_reference_at': reference_at, 'date_metadata_available_at': review.isoformat(),
        'display_timezone_context': 'Asia/Shanghai',
        'display_timezone_basis': 'project_browser_context_not_source_timestamp_zone',
    }
    # Consume only the date label's prefix; don't parse arbitrary body/location numbers.
    text = re.sub(r'^\s*(?:编辑于|发布于|发表于)\s*', '', raw).strip()
    exact = re.match(r'^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?(?:Z|[+-]\d{2}:\d{2}))(?!\d)', text)
    full = re.match(r'^(\d{4})[-/年](\d{1,2})[-/月](\d{1,2})(?:日)?(?!\d)', text)
    short = re.match(r'^(\d{2})-(\d{2})(?!\d)', text)
    rule_applies = bool(rule and rule.get('status') == 'sample_verified'
                        and rule.get('surface') == 'xiaohongshu_web_detail'
                        and rule.get('omitted_year_policy') == 'reference_calendar_year'
                        and kind in rule.get('record_kinds', [])
                        and ref.year == rule.get('reference_year'))
    if short and rule_applies and parse_aware(rule['verified_at']) > review:
        raise ValueError('Rule evidence not yet available at review cutoff')
    try:
        if exact:
            value = parse_aware(exact[1])
            if value > parse_aware(reference_at):
                result['date_status'] = 'future_quarantined'
                return result
            day = value.astimezone(BEIJING).date()
            # Unmarked exact note datetime follows legacy publication convention.
            if event == 'note_date_unmarked':
                event = result['date_event_kind'] = 'published'
                result['date_role_basis'] = 'legacy_full_datetime_publication_field'
            result[event + '_at'] = value.isoformat()
            result.update(date_precision='exact_datetime', date_year_basis='observed')
        elif full:
            day = date(*map(int, full.groups()))
            result.update(date_precision='day', date_year_basis='observed')
        elif short:
            result['date_precision'] = 'month_day'
            if not rule_applies:
                return result
            day = date(ref.year, *map(int, short.groups()))
            result.update(date_precision='day', date_year_basis='inferred_from_sample_verified_display_rule',
                          date_rule_id=rule['rule_id'])
        else:
            # Relative strings are retained; don't silently compute their exact timestamps.
            if re.search(r'今天|昨天|前天|\d+\s*(?:分钟|小时|天)前', text):
                result['date_precision'] = 'relative_display'
            return result
    except ValueError:
        result['date_status'] = 'invalid_displayed_date'
        return result
    if day > ref.date():
        result.update(date_status='future_quarantined')
        return result
    result['displayed_date'] = day.isoformat()
    if event in {'published', 'edited', 'commented'}:
        result[event + '_date'] = day.isoformat()
    # An unlabeled note date is deliberately not asserted to be first publication.
    result['date_status'] = 'resolved_with_inferred_year' if result['date_rule_id'] else 'resolved_observed'
    return result
