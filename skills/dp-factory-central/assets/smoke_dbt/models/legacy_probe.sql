-- synthetic stand-in for a legacy view (Teradata-style column names), with one planted duplicate key on 2026-01-31
select * from values
    ('2026-01-30'::date, 1001, 'SRC_A', 'C1', 'ENTITY_1', 120.50),
    ('2026-01-30'::date, 1002, 'SRC_B', 'C2', 'ENTITY_2', -40.00),
    ('2026-01-31'::date, 1001, 'SRC_A', 'C1', 'ENTITY_1', 99.99),
    ('2026-01-31'::date, 1001, 'SRC_A', 'C1', 'ENTITY_1', 99.99)
    as t(AD15_SUMMARY_DATE, AD11_ACCOUNT_IDENTIFIER, MI03_SOURCE_SYSTEM, MI01_CUSTOMER_IDENTIFIER, TRADING_ENTITY, B02_LEDGER_BALANCE_GBP)
