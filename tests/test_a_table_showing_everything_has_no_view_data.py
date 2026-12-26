"""A table visual that hides none of its columns offers no "View data".

"View data" opens every column of a visual's rows as a table. On a table
visual with nothing hidden that is the same rows again, under a second link
(report preview, 2026-12-26, Table 4, Missouri publishers). It stays on a
chart, and on a table that hides a column the data has.
"""

from tests.chart_runtime import run

ROWS = '[{"Publisher": "Mound City News", "Owner": "Adam Johnson", "URL": "x"}]'


def more(config, data=ROWS):
    return run(f"console.log(JSON.stringify(T.viewsMoreData({config}, {data})));")


def test_a_table_with_nothing_hidden_has_nothing_more_to_view():
    assert more('{"kind": "table"}') is False
    assert more('{"kind": "table", "hidden_columns": ""}') is False


def test_a_hidden_column_that_is_not_in_the_data_hides_nothing():
    assert more('{"kind": "table", "hidden_columns": "Address"}') is False


def test_a_table_hiding_a_column_keeps_the_link():
    assert more('{"kind": "table", "hidden_columns": "URL"}') is True


def test_named_tables_are_each_looked_at():
    data = '{"counties": [{"County": "Boone"}], "outlets": ' + ROWS + "}"
    assert more('{"kind": "table", "hidden_columns": "Owner"}', data) is True


def test_a_chart_keeps_the_link():
    assert more('{"kind": "bar"}') is True
