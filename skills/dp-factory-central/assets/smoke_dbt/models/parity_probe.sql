-- synthetic stand-in for a newly built published model: the same facts as legacy_probe, without the duplicate
select * from values
    ('2026-01-30'::date, 1001, 'SRC_A', 'C1', 'ENTITY_1', 120.50),
    ('2026-01-30'::date, 1002, 'SRC_B', 'C2', 'ENTITY_2', -40.00),
    ('2026-01-31'::date, 1001, 'SRC_A', 'C1', 'ENTITY_1', 99.99)
    as t(summary_date, account_source_id, source_system, customer_group_id, trading_entity, ledger_balance_gbp)
