-- rule: ledger balance text with a trailing sign ('123.45-') or a DR indicator is negative; currency codes upper(trim())
select account_idr::number(18, 0) as account_source_id,
       case when rtrim(trim(ledger_bal), '-') <> trim(ledger_bal) then -1 * try_to_number(rtrim(trim(ledger_bal), '-'), 18, 2)
            when upper(trim(cr_dr_ind)) = 'DR' then -1 * try_to_number(trim(ledger_bal), 18, 2)
            else try_to_number(trim(ledger_bal), 18, 2) end as ledger_balance,
       upper(trim(ccy_code)) as currency_code
from {{ ref('sign_input') }}
