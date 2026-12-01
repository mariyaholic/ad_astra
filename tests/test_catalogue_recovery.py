"""Catalogue outage fallback and provenance contracts."""

import pytest
import requests

from cygnus import priorart
from cygnus.campaign.tiers import decide
from cygnus.multi.archives.astronomy import (
    SIMBAD_MIRRORS,
    SIMBAD_TAP,
    VIZIER_ASU,
    VIZIER_IDIA_ASU,
    VIZIER_TAP,
    SimbadAdapter,
    VizierAdapter,
)
from cygnus.multi.archives.base import AdapterUnavailable, Target


def response(body, status=200):
    r = requests.Response()
    r.status_code = status
    r._content = body.encode()
    r.encoding = 'utf-8'
    r.url = 'https://example.test/'
    return r


@pytest.mark.parametrize('failure', ['404', 'timeout'])
def test_priorart_simbad_recovers_after_primary_and_cfa_fail(monkeypatch, failure):
    monkeypatch.delenv('CYGNUS_MIRROR_FIRST', raising=False)
    seen = []

    def post(url, **kwargs):
        seen.append(url)
        if url == priorart._SIMBAD_TAP:
            if failure == 'timeout':
                raise requests.Timeout('fixture timeout')
            return response('', 404)
        if url == priorart._SIMBAD_CFA_TAP:
            raise requests.Timeout('fixture timeout')
        return response('main_id,otype,ra,dec\nStar,*,120,-20\n')

    monkeypatch.setattr(requests, 'post', post)
    result = priorart.catalogue_audit(120, -20, services=['SIMBAD'])['SIMBAD']
    assert seen == [priorart._SIMBAD_TAP, priorart._SIMBAD_CFA_TAP, priorart._SIMBAD_CDS_TAP]
    assert result['state'] == 'done' and result['matches'] == ['Star (*)']
    assert len(result['attempts']) == 3 and result['endpoint'] == priorart._SIMBAD_CDS_TAP


def test_priorart_vizier_tries_idia_after_harvard_timeout(monkeypatch):
    monkeypatch.delenv('CYGNUS_MIRROR_FIRST', raising=False)
    monkeypatch.setattr(requests, 'post', lambda *args, **kwargs: response('', 404))
    body = ('#Name: B/vsx/vsx\n' + ''.join(
        f'#Column\t{x}\t(A)\n' for x in ('Name', 'Type', 'Period', 'RAJ2000', 'DEJ2000')))
    def get(url, **kwargs):
        if url == priorart._VIZIER_CFA_ASU:
            raise requests.Timeout('fixture timeout')
        return response(body)
    monkeypatch.setattr(requests, 'get', get)
    result = priorart.catalogue_audit(120, -20, services=['VSX'])['VSX']
    assert result['state'] == 'done' and result['rows'] == []
    assert result['endpoint'] == priorart._VIZIER_IDIA_ASU and len(result['attempts']) == 3


@pytest.mark.parametrize('failure', ['404', 'timeout'])
def test_multi_simbad_falls_back_and_preserves_attempts(monkeypatch, failure):
    monkeypatch.delenv('CYGNUS_MIRROR_FIRST', raising=False)
    seen = []

    def http(url, **kwargs):
        seen.append(url)
        if url == SIMBAD_TAP:
            if failure == 'timeout':
                raise requests.Timeout('fixture timeout')
            return response('', 404)
        if url == SIMBAD_MIRRORS[0]:
            raise requests.Timeout('fixture timeout')
        return response('main_id,otype,ra,dec,pmra,pmdec,sep_deg\nStar,*,120,-20,0,0,0\n')

    ref, = SimbadAdapter(http=http).discover(Target('star', 120, -20))
    assert seen == [SIMBAD_TAP, *SIMBAD_MIRRORS]
    assert ref.extra['rows'][0]['main_id'] == 'Star'
    assert len(ref.extra['catalogue_attempts']) == 3
    assert ref.extra['catalogue_endpoint'] == SIMBAD_MIRRORS[1]


@pytest.mark.parametrize('rows', [[], ['Star\tEA\t2\t120\t-20']])
def test_multi_vizier_asu_fallback_records_table(monkeypatch, rows):
    monkeypatch.delenv('CYGNUS_MIRROR_FIRST', raising=False)
    columns = ['Name', 'Type', 'Period', 'RAJ2000', 'DEJ2000']
    body = '#Name: B/vsx/vsx\n' + ''.join(f'#Column\t{x}\t(A)\n' for x in columns)
    if rows:
        body += '\t'.join(columns) + '\n \t \td\tdeg\tdeg\n----\t----\t----\t----\t----\n' + '\n'.join(rows) + '\n'
    def http(url, **kwargs):
        return response('', 404) if url == VIZIER_TAP else response(body)
    ref, = VizierAdapter(http=http).discover(Target('star', 120, -20))
    assert ref.extra['catalogue_endpoint'] == VIZIER_ASU
    assert len(ref.extra['rows']) == len(rows)
    assert len(ref.extra['catalogue_attempts']) == 2
    assert set(columns) <= set(ref.extra['column_names'])


def test_multi_vizier_tries_idia_after_harvard_timeout(monkeypatch):
    monkeypatch.delenv('CYGNUS_MIRROR_FIRST', raising=False)
    body = '#Name: B/vsx/vsx\n' + ''.join(
        f'#Column\t{x}\t(A)\n' for x in ('Name', 'Type', 'Period', 'RAJ2000', 'DEJ2000'))
    def http(url, **kwargs):
        if url == VIZIER_TAP:
            return response('', 404)
        if url == VIZIER_ASU:
            raise requests.Timeout('fixture timeout')
        return response(body)
    ref, = VizierAdapter(http=http).discover(Target('star', 120, -20))
    assert ref.extra['catalogue_endpoint'] == VIZIER_IDIA_ASU
    assert len(ref.extra['catalogue_attempts']) == 3


def test_multi_vizier_rejects_html_from_all_routes(monkeypatch):
    monkeypatch.delenv('CYGNUS_MIRROR_FIRST', raising=False)
    with pytest.raises(AdapterUnavailable):
        VizierAdapter(http=lambda url, **kwargs: response('<html>maintenance</html>')).discover(Target('star', 120, -20))


def test_multi_simbad_does_not_retry_bad_query(monkeypatch):
    monkeypatch.delenv('CYGNUS_MIRROR_FIRST', raising=False)
    calls = []
    def http(url, **kwargs):
        calls.append(url)
        return response('bad query', 400)
    with pytest.raises(AdapterUnavailable):
        SimbadAdapter(http=http).discover(Target('star', 120, -20))
    assert calls == [SIMBAD_TAP]


def test_simbad_generic_tap_keeps_arbitrary_adql_contract():
    adapter = SimbadAdapter(http=lambda url, **kwargs: response('oid,main_id\n42,Star\n'))
    assert adapter.tap_csv(SIMBAD_TAP, 'SELECT oid, main_id FROM basic') == [{'oid': '42', 'main_id': 'Star'}]


def test_multi_vizier_rejects_unrelated_csv_header(monkeypatch):
    monkeypatch.delenv('CYGNUS_MIRROR_FIRST', raising=False)
    with pytest.raises(AdapterUnavailable):
        VizierAdapter(http=lambda url, **kwargs: response('status\nok\n')).discover(Target('star', 120, -20))


def test_failed_catalogue_keeps_lead_at_t1():
    names = ['Period aliases (repeat events)', 'Calibrated false-alarm threshold',
             'Moving objects at screen-event epochs', 'Event-time prior art']
    checks = [{'name': n, 'state': 'passed'} for n in names]
    checks.append({'name': 'Catalogue cross-match', 'state': 'inconclusive'})
    decision = decide({'outcome': 'lead', 'checks': checks})
    assert decision.tier == 'T1'
    assert 'catalogue cross-match not passed' in decision.blockers
