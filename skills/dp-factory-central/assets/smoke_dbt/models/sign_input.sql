-- synthetic landing rows (text, as a source extract delivers them)
select * from values ('1001', '123.45-', '', 'gbp '), ('1002', '10.00', 'DR', 'EUR')
    as t(account_idr, ledger_bal, cr_dr_ind, ccy_code)
