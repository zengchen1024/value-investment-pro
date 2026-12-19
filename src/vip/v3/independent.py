"""Rebuild annual statements from raw model assumptions using Decimal, not main outputs."""
from decimal import Decimal as D, localcontext
from ..engine import require, close


def reconstruct(m, result):
    def d(x):
        return D(str(x))

    with localcontext() as ctx:
        ctx.prec = 40
        previous = {k: d(v) for k, v in m['base'].items()}
        flows, dividend_per_share_history, rows = [], [], []
        for raw_assumptions in m['years']:
            a = {k: d(v) for k, v in raw_assumptions.items()}
            revenue = previous['revenue'] * (1 + a['volume_growth']) * (1 + a['price_growth'])
            ebit = revenue * a['ebit_margin']
            tax = a['tax_rate']
            nopat = ebit * (1 - tax)
            nwc = revenue * a['nwc_ratio']
            interest = previous['debt'] * a['interest_rate']
            net_income = (ebit + a['investment_income'] - interest) * (1 - tax)
            parent_profit = net_income - a['minority_profit']
            dividend = max(parent_profit, D(0)) * a['payout']
            shares = previous['shares'] - a['buyback'] / a['buyback_price']
            fcff = nopat + a['da'] - a['capex'] + previous['nwc'] - nwc
            ppe = previous['ppe'] + a['capex'] - a['da']
            debt = previous['debt'] + a['debt_change']
            equity = previous['equity'] + net_income - dividend - a['buyback'] - a['minority_dividend']
            cash = equity + debt - ppe - nwc - previous['investments']
            minority_equity = previous['minority_equity'] + a['minority_profit'] - a['minority_dividend']
            dividend_per_share = dividend / shares
            row = dict(year=a['year'], revenue=revenue, ebit=ebit, nopat=nopat, nwc=nwc, fcff=fcff,
                       net_income_parent=parent_profit, shares=shares, eps=parent_profit / shares,
                       dividend_per_share=dividend_per_share, cash=cash, debt=debt, ppe=ppe, equity=equity,
                       minority_equity=minority_equity, investments=previous['investments'])
            rows.append(row)
            flows.append(fcff)
            dividend_per_share_history.append(dividend_per_share)
            previous = row

        growth = d(m['terminal']['growth'])
        wacc = d(m['wacc'])
        terminal_fcff = previous['nopat'] * (1 + growth) * (1 - growth / d(m['terminal']['incremental_roic']))
        enterprise_value = terminal_fcff / (wacc - growth)
        for flow in reversed(flows):
            enterprise_value = (enterprise_value + flow) / (1 + wacc)
        bridge = {k: d(v) for k, v in m['bridge'].items()}
        net_nonoperating = (bridge['cash'] + bridge['investments']
                            - sum(bridge[k] for k in ('restricted_cash', 'operating_cash', 'debt', 'minority_value', 'other_claims')))
        equity_value = enterprise_value + net_nonoperating
        per_share = equity_value / d(m['base']['shares'])
        exit_price = previous['eps'] * d(m['exit_pe'])
        required_return = d(m['required_return'])
        return_ceiling = (sum(x / (1 + required_return) ** (i + 1) for i, x in enumerate(dividend_per_share_history))
                          + exit_price / (1 + required_return) ** len(dividend_per_share_history))

        expected = {'terminal_fcff': terminal_fcff, 'exit_price': exit_price, 'return_ceiling': return_ceiling,
                    'buy_ceiling': min(return_ceiling, per_share * (1 - d(m['margin'])))}
        require(len(result['rows']) == len(rows), 'independent row count mismatch')
        for rebuilt, actual in zip(rows, result['rows']):
            for key, value in rebuilt.items():
                require(close(float(value), actual[key], 1e-8), 'independent reconstruction mismatch: ' + key)
        for key, value in expected.items():
            require(close(float(value), result[key], 1e-8), 'independent model mismatch: ' + key)
        valuation = dict(enterprise_value=enterprise_value, net_nonoperating=net_nonoperating,
                         equity_value=equity_value, per_share=per_share)
        for key, value in valuation.items():
            require(close(float(value), result['valuation'][key], 1e-8), 'independent valuation mismatch: ' + key)
        rate = d(result['investor_irr'])
        price = d(m['price'])
        if rate > -1:
            discounted = exit_price
            for dividend in reversed(dividend_per_share_history):
                discounted = (discounted + dividend) / (1 + rate)
            require(close(float(discounted), float(price), 1e-8), 'independent IRR mismatch')
        else:
            require(exit_price == 0 and sum(dividend_per_share_history) == 0, 'invalid -100% return')
    return {'status': 'PASS', 'method': 'Decimal independent statement reconstruction and backward discounting',
            'economic_assumptions': 'NOT_CERTIFIED'}
