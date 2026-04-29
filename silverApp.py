import streamlit as st
import json
import os
from kiteconnect import KiteConnect
from datetime import datetime
import pandas as pd
import plotly.graph_objects as go
import numpy as np
import requests
from bs4 import BeautifulSoup
import platform
import time
import re
from scipy.stats import norm
import math

CONFIG_FILE = "config.json"

# Display victory overlay
def display_victory_overlay(pnl_amount):
    """Display a victory overlay when milestone is reached or for testing"""
    is_test = pnl_amount == 0
    
    if is_test:
        message = "Test Mode Success"
    else:
        message = f"₹{pnl_amount:,.0f} Profit Added"
    
    overlay_html = f"""
    <div id="victory-overlay" style='
        position: fixed;
        top: 0;
        left: 0;
        width: 100%;
        height: 100%;
        display: flex;
        align-items: center;
        justify-content: center;
        z-index: 9999;
        background: rgba(0, 0, 0, 0.6);
        animation: fadeInOverlay 0.4s ease-in, fadeOut 0.5s ease-out 4.5s forwards;
    '>
        <div style='
            background: rgba(0, 0, 0, 0.8);
            border: 1px solid #D4A574;
            border-radius: 30px;
            padding: 40px 60px;
            text-align: center;
            animation: scaleInVictory 0.6s cubic-bezier(0.34, 1.56, 0.64, 1);
            box-shadow: 0 0 40px rgba(212, 165, 116, 0.5);
        '>
            <div style='
                font-size: 80px;
                margin: 0;
                padding: 0;
                line-height: 1;
            '>🏆</div>
            
            <div style='
                font-size: 48px;
                font-weight: 900;
                color: #D4A574;
                margin: 15px 0;
                text-shadow: 0 0 15px rgba(212, 165, 116, 0.6);
                letter-spacing: 3px;
            '>Champion</div>
            
            <div style='
                font-size: 22px;
                color: #00FF00;
                margin: 15px 0;
                font-weight: bold;
                text-shadow: 0 0 10px rgba(0, 255, 0, 0.4);
            '>{message}</div>
        </div>
    </div>
    
    <style>
        @keyframes fadeInOverlay {{
            from {{
                opacity: 0;
            }}
            to {{
                opacity: 1;
            }}
        }}
        
        @keyframes scaleInVictory {{
            from {{
                transform: scale(0.4) rotate(-5deg);
                opacity: 0;
            }}
            to {{
                transform: scale(1) rotate(0deg);
                opacity: 1;
            }}
        }}
        
        @keyframes fadeOut {{
            from {{
                opacity: 1;
                pointer-events: auto;
            }}
            to {{
                opacity: 0;
                pointer-events: none;
            }}
        }}
    </style>
    """
    st.html(overlay_html)

# Load config
def load_config():
    if os.path.exists(CONFIG_FILE):
        with open(CONFIG_FILE, "r") as f:
            config = json.load(f)
            return config
    return {}

# Save config
def save_config(config):
    with open(CONFIG_FILE, "w") as f:
        json.dump(config, f, indent=2)

# Fetch Silver LTP from investing.com as fallback
def fetch_silver_ltp_fallback():
    """
    Fetch silver price from investing.com using web scraping
    This is a fallback when Kite API credentials are invalid
    Returns: silver price or 0 if unable to fetch
    """
    try:
        url = "https://www.investing.com/commodities/silver"
        headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
        }
        
        response = requests.get(url, headers=headers, timeout=10)
        response.raise_for_status()
        
        soup = BeautifulSoup(response.content, 'html.parser')
        
        # Try multiple selectors to find the price
        price = 0
        
        # Selector 1: span with class containing "text" and "xl"
        price_elem = soup.find('span', {'class': lambda x: x and 'text-xl' in x and 'font-bold' in x})
        if price_elem:
            try:
                price_text = price_elem.text.strip().replace(',', '')
                price = float(price_text)
                return price
            except:
                pass
        
        # Selector 2: Look for any span with large font size containing a number
        for span in soup.find_all('span'):
            try:
                text = span.text.strip()
                # Check if it looks like a price (5-6 digits with or without decimal)
                if text and not any(c.isalpha() for c in text.replace('.', '').replace(',', '')):
                    value = float(text.replace(',', ''))
                    # Silver prices should be in reasonable range (60-100 USD per oz typically, scaled for Indian market)
                    if 10000 < value < 100000:
                        return value
            except:
                continue
        
        print("Warning: Could not extract silver price from investing.com")
        return 0
        
    except Exception as e:
        print(f"Error fetching silver LTP from investing.com: {str(e)}")
        return 0

# Calculate Factor and CE/PE Shift
def calculate_factor_and_dte(expiry_date):
    """
    Calculate factor and DTE from expiry date (used globally to ensure consistency)
    
    Factor Formula:
    - dte = days to expiry
    - factor = 1 - (dte/30) * 0.4
    - factor = round(max(0.6, min(1, factor)), 2)
    
    Args:
        expiry_date: Expiry date in "YYYY-MM-DD" format
    
    Returns:
        dict with 'factor' and 'dte' values
    """
    try:
        from datetime import datetime as dt
        exp = dt.strptime(expiry_date, "%Y-%m-%d").date()
        today = dt.now().date()
        dte = (exp - today).days
        
        # Factor formula: 1 - (dte/30) * 0.4, bounded between 0.6 and 1.0
        factor = 1 - (dte / 30) * 0.4
        factor = round(max(0.6, min(1, factor)), 2)
        
        return {'factor': factor, 'dte': dte}
    except Exception as e:
        print(f"Error calculating factor: {str(e)}")
        return {'factor': 0.8, 'dte': 0}


def calculate_factor_and_shift(current_price, original_ce_strike, original_pe_strike, ce_avg_price, pe_avg_price, expiry_date, global_factor=None, global_dte=None):
    """
    Calculate factor based on DTE and determine CE/PE shift triggers
    
    Factor Formula:
    - dte = days to expiry
    - factor = 1 - (dte/30) * 0.4
    - factor = round(max(0.6, min(1, factor)), 2)
    
    Combined Premium = CE average_price + PE average_price (single lot, no multiplier)
    
    Shift Triggers:
    - CE Trigger = original_ce_strike + (combined_premium * factor)
    - PE Trigger = original_pe_strike - (combined_premium * factor)
    
    When current_price >= CE Trigger OR current_price <= PE Trigger:
    - Shift to new ATM strike (round current_price to nearest 5000)
    
    Args:
        current_price: Current future price
        original_ce_strike: Original CE strike (e.g., 260000)
        original_pe_strike: Original PE strike (e.g., 260000)
        ce_avg_price: CE average entry price
        pe_avg_price: PE average entry price
        expiry_date: Expiry date in "YYYY-MM-DD" format
        global_factor: Optional - use this factor value instead of calculating (for consistency)
        global_dte: Optional - use this DTE value instead of calculating (for consistency)
    
    Returns:
        dict with factor, CE/PE triggers, and shift recommendation
    """
    try:
        # Use global factor/dte if provided, otherwise calculate
        if global_factor is not None and global_dte is not None:
            factor = global_factor
            dte = global_dte
        else:
            # Calculate factor based on days to expiry
            from datetime import datetime as dt
            exp = dt.strptime(expiry_date, "%Y-%m-%d").date()
            today = dt.now().date()
            dte = (exp - today).days
            
            # Factor formula: 1 - (dte/30) * 0.4, bounded between 0.6 and 1.0
            factor = 1 - (dte / 30) * 0.4
            factor = round(max(0.6, min(1, factor)), 2)
        
    except Exception as e:
        print(f"Error calculating factor: {str(e)}")
        factor = 0.8  # Default factor
    
    # Combined premium = CE avg price + PE avg price (no multiplier)
    combined_premium = ce_avg_price + pe_avg_price
    
    # Calculate shift amount based on combined premium * factor
    shift_amount = combined_premium * factor
    
    # Calculate CE and PE shift triggers
    ce_trigger = original_ce_strike + shift_amount
    pe_trigger = original_pe_strike - shift_amount
    
    # Determine if shift is needed
    shift_direction = "NO_SHIFT"
    atm_strike = original_ce_strike  # Default to original
    
    if current_price >= ce_trigger:
        shift_direction = "SHIFT_UP"
        # New ATM strike = round current price to nearest 5000
        atm_strike = int(round(current_price / 5000) * 5000)
    elif current_price <= pe_trigger:
        shift_direction = "SHIFT_DOWN"
        # New ATM strike = round current price to nearest 5000
        atm_strike = int(round(current_price / 5000) * 5000)
    else:
        # Price is between triggers - use original strike
        atm_strike = original_ce_strike
    
    return {
        'factor': factor,
        'dte': dte,
        'ce_avg_price': ce_avg_price,
        'pe_avg_price': pe_avg_price,
        'combined_premium': round(combined_premium, 2),
        'shift_amount': round(shift_amount, 2),
        'ce_trigger': round(ce_trigger, 2),
        'pe_trigger': round(pe_trigger, 2),
        'current_price': current_price,
        'original_ce_strike': int(original_ce_strike),
        'original_pe_strike': int(original_pe_strike),
        'recommended_new_strike': int(atm_strike),
        'shift_direction': shift_direction,
        'shift_needed': shift_direction != "NO_SHIFT"
    }

# Fetch positions from Kite API
def fetch_positions_from_kite(api_key, access_token):
    """
    Fetch open positions from Kite API
    Returns: list of positions or empty list if error
    """
    try:
        kite = KiteConnect(api_key=api_key)
        kite.set_access_token(access_token)
        
        # Fetch positions
        positions = kite.positions()
        net_positions = positions.get("net", []) if positions else []
        
        return net_positions
    except Exception as e:
        st.error(f"Could not fetch positions from Kite: {str(e)}")
        return []

# Fetch positions from Kite API
def fetch_positions_from_kite(api_key, access_token):
    """
    Fetch open positions from Kite API
    Returns: list of positions or empty list if error
    """
    try:
        kite = KiteConnect(api_key=api_key)
        kite.set_access_token(access_token)
        
        # Fetch positions
        positions = kite.positions()
        net_positions = positions.get("net", []) if positions else []
        
        return net_positions
    except Exception as e:
        st.error(f"Could not fetch positions from Kite: {str(e)}")
        return []

# Format positions for display and storage
def format_positions_for_storage(kite_positions):
    """
    Format Kite API positions for storage in config
    """
    formatted = []
    for pos in kite_positions:
        formatted.append({
            "tradingsymbol": pos.get("tradingsymbol", ""),
            "exchange": pos.get("exchange", ""),
            "instrument_token": pos.get("instrument_token", 0),
            "quantity": pos.get("quantity", 0),
            "buy_value": pos.get("buy_value", 0),
            "sell_value": pos.get("sell_value", 0),
            "average_price": pos.get("average_price", 0)
        })
    return formatted

# Fetch LTP from Kite API
def fetch_kite_ltp(api_key, access_token, symbol):
    """
    Fetch LTP for a given symbol from Kite API
    Returns: float with price or 0 if error
    """
    try:
        kite = KiteConnect(api_key=api_key)
        kite.set_access_token(access_token)
        
        # Fetch LTP
        ltp_data = kite.ltp(symbol)
        
        if symbol in ltp_data:
            return ltp_data[symbol].get("last_price", 0)
        return 0
    except Exception as e:
        return 0

# Get LTP for instruments
    """
    Fetch LTP from Kite API for the given symbol
    Falls back to web scraping from investing.com if API fails
    symbol_with_exchange format: "EXCHANGE:SYMBOL" (e.g., "MCX:SILVERM25JUNFUT")
    """
    try:
        kite = KiteConnect(api_key=api_key)
        kite.set_access_token(access_token)
        
        ltp_data = kite.ltp(symbol_with_exchange)
        if symbol_with_exchange in ltp_data:
            price = ltp_data[symbol_with_exchange].get("last_price", 0)
            if price > 0:
                return price
    except Exception as e:
        print(f"Error fetching LTP from Kite: {str(e)}")
    
    # Fallback to web scraping if Kite API fails
    print("Falling back to investing.com for silver price...")
    return fetch_silver_ltp_fallback()



# Get LTP for instruments
def get_ltp_data(api_key, access_token, positions):
    try:
        kite = KiteConnect(api_key=api_key)
        kite.set_access_token(access_token)
        
        # Get instrument tokens
        instruments = [f"{pos.get('exchange')}:{pos.get('tradingsymbol')}" for pos in positions]
        
        # Fetch LTP
        ltp_data = kite.ltp(instruments)
        
        return ltp_data
    except Exception as e:
        st.warning(f"Could not fetch LTP: {str(e)}")
        return {}

# Calculate P&L and change
def calculate_pnl_and_change(position, ltp):
    avg_price = position.get("average_price", 0)
    quantity = position.get("quantity", 0)
    multiplier = 5  # MCX commodity multiplier
    
    # P&L calculation with multiplier
    pnl = ((avg_price - ltp) * abs(quantity) if quantity < 0 else (ltp - avg_price) * quantity) * multiplier
    
    # Change percentage
    change_pct = ((ltp - avg_price) / avg_price * 100) if avg_price > 0 else 0
    
    return pnl, change_pct

# Fetch market depth data for a symbol
def fetch_market_depth(api_key, access_token, symbol):
    """
    Fetch market depth (bid-ask data) for a symbol
    Returns: dict with depth, ltp, and volume info
    """
    try:
        kite = KiteConnect(api_key=api_key)
        kite.set_access_token(access_token)
        
        # Fetch quote data which includes depth
        quote_data = kite.quote(symbol)
        
        if symbol in quote_data:
            data = quote_data[symbol]
            return {
                'ltp': data.get('last_price', 0),
                'volume': data.get('volume', 0),
                'bid': data.get('bid', 0),
                'ask': data.get('ask', 0),
                'bids': data.get('depth', {}).get('buy', []),
                'asks': data.get('depth', {}).get('sell', []),
            }
        return None
    except Exception as e:
        print(f"Could not fetch market depth for {symbol}: {str(e)}")
        return None

# Extract straddle/strangle data from positions
def extract_strategy_data(positions):
    """
    Extract call and put data for straddle/strangle strategy
    Returns: dict with call, put, premium, strike info
    """
    calls = [p for p in positions if 'CE' in p.get('tradingsymbol', '')]
    puts = [p for p in positions if 'PE' in p.get('tradingsymbol', '')]
    
    if not calls or not puts:
        return None
    
    call = calls[0]
    put = puts[0]
    
    # Extract strike price from symbol (e.g., SILVERM26MAY260000CE -> 260000)
    call_symbol = call.get('tradingsymbol', '')
    put_symbol = put.get('tradingsymbol', '')
    
    # Extract strike: get all digits at the end before CE/PE
    try:
        # For format like SILVERM26MAY260000CE, extract digits before CE
        call_strike = float(call_symbol.replace('CE', '').replace('PE', '')[-6:])
    except:
        call_strike = 0
    
    try:
        # For format like SILVERM26MAY260000PE, extract digits before PE
        put_strike = float(put_symbol.replace('PE', '').replace('CE', '')[-6:])
    except:
        put_strike = 0
    
    # Calculate premium collected
    call_premium = call.get('sell_value', 0)  # Premium collected from short call
    put_premium = put.get('sell_value', 0)   # Premium collected from short put
    total_premium = call_premium + put_premium
    
    # Get average prices
    call_avg_price = call.get('average_price', 0)
    put_avg_price = put.get('average_price', 0)
    total_avg_price = call_avg_price + put_avg_price
    
    # Determine if straddle (same strike) or strangle (different strikes)
    strategy_type = "Straddle" if call_strike == put_strike else "Strangle"
    
    return {
        'type': strategy_type,
        'call_strike': call_strike,
        'put_strike': put_strike,
        'call_premium': call_premium,
        'put_premium': put_premium,
        'total_premium': total_premium,
        'call_avg_price': call_avg_price,
        'put_avg_price': put_avg_price,
        'total_avg_price': total_avg_price,
        'call_quantity': abs(call.get('quantity', 0)),
        'put_quantity': abs(put.get('quantity', 0)),
    }

# Calculate straddle/strangle payoff
def calculate_payoff(price, strategy_data):
    """
    Calculate payoff for straddle/strangle at a given price
    Multiplier: 5 (1 lot = 5 silver points)
    Premium is already in rupees (total amount collected for the quantity)
    """
    if not strategy_data:
        return 0
    
    call_strike = strategy_data['call_strike']
    put_strike = strategy_data['put_strike']
    total_premium = strategy_data['total_premium']  # Already in rupees
    quantity = strategy_data['call_quantity']
    multiplier = 5  # MCX: 1 lot = 5 points
    
    # Loss from short call: max(price - strike, 0) * multiplier * quantity
    call_loss = max(price - call_strike, 0) * multiplier * quantity
    
    # Loss from short put: max(strike - price, 0) * multiplier * quantity
    put_loss = max(put_strike - price, 0) * multiplier * quantity
    
    # Total payoff = Premium Collected - Losses
    total_payoff = total_premium - call_loss - put_loss
    
    return total_payoff

# Calculate ATM strike (nearest multiple of 5000)
def get_atm_strike(ltp):
    """
    Get the ATM strike (nearest multiple of 5000) based on current LTP
    """
    if ltp <= 0:
        return 0
    atm_strike = round(ltp / 5000) * 5000
    return atm_strike

# Generate ATM strikes range
def generate_atm_strikes(atm_strike, num_strikes=3):
    """
    Generate strike prices: ATM + 3 above + 3 below
    Returns list of 7 strikes
    """
    strikes = []
    for i in range(-num_strikes, num_strikes + 1):
        strikes.append(atm_strike + (i * 5000))
    return strikes

# Black-Scholes Option Pricing Model
def black_scholes_price(S, K, T, r, sigma, option_type='call'):
    """
    Calculate option price using Black-Scholes formula
    
    Args:
        S: Current spot price (stock/silver price)
        K: Strike price
        T: Time to expiry (in years)
        r: Risk-free rate
        sigma: Volatility (annualized)
        option_type: 'call' or 'put'
    
    Returns:
        Option price
    """
    try:
        # Calculate d1 and d2
        d1 = (math.log(S / K) + (r + 0.5 * sigma ** 2) * T) / (sigma * math.sqrt(T))
        d2 = d1 - sigma * math.sqrt(T)
        
        # Calculate option price
        if option_type.lower() == 'call':
            price = S * norm.cdf(d1) - K * math.exp(-r * T) * norm.cdf(d2)
        else:  # put
            price = K * math.exp(-r * T) * norm.cdf(-d2) - S * norm.cdf(-d1)
        
        return price
    except Exception as e:
        return 0

# Calculate Implied Volatility using Black-Scholes reverse calculation (Newton-Raphson)
def calculate_implied_volatility(option_price, S, K, T, r=0.05, option_type='call', initial_vol=0.5):
    """
    Calculate Implied Volatility using Newton-Raphson method
    Reverse Black-Scholes formula to find volatility from observed option price
    
    Args:
        option_price: Observed option price (LTP/premium)
        S: Current spot price (silver future price)
        K: Strike price
        T: Time to expiry (in years)
        r: Risk-free rate (default 5%)
        option_type: 'call' or 'put'
        initial_vol: Initial guess for volatility (default 50%)
    
    Returns:
        Implied Volatility as percentage (annualized)
    """
    if option_price <= 0 or S <= 0 or K <= 0 or T <= 0:
        return 0
    
    try:
        # Newton-Raphson method to find IV
        sigma = initial_vol
        max_iterations = 100
        tolerance = 1e-6
        
        for i in range(max_iterations):
            # Calculate price at current sigma
            d1 = (math.log(S / K) + (r + 0.5 * sigma ** 2) * T) / (sigma * math.sqrt(T))
            d2 = d1 - sigma * math.sqrt(T)
            
            # Calculate option price at current sigma
            if option_type.lower() == 'call':
                price = S * norm.cdf(d1) - K * math.exp(-r * T) * norm.cdf(d2)
            else:  # put
                price = K * math.exp(-r * T) * norm.cdf(-d2) - S * norm.cdf(-d1)
            
            # Calculate vega (derivative of price with respect to sigma)
            vega = S * norm.pdf(d1) * math.sqrt(T)
            
            # Check convergence
            diff = price - option_price
            if abs(diff) < tolerance:
                # Convert to percentage and annualize
                iv_percentage = sigma * 100
                return iv_percentage
            
            # Newton-Raphson update
            if vega < 0.001:  # Avoid division by very small numbers
                break
            
            sigma = sigma - diff / vega
            
            # Keep sigma reasonable (between 0.01 and 5.0)
            if sigma < 0.01:
                sigma = 0.01
            if sigma > 5.0:
                sigma = 5.0
        
        # Return final sigma as percentage
        iv_percentage = sigma * 100
        return iv_percentage
        
    except Exception as e:
        return 0

# Fetch call and put option premiums (LTP) for given strikes from Kite API
def fetch_option_chain_data(api_key, access_token, strikes, symbol_base, future_price=0, expiry_date=""):
    """
    Fetch call and put option premiums (LTP) for given strikes from Kite API
    Uses MCX exchange format: MCX:SILVER[YY][MMM][STRIKE]CE/PE
    Example: MCX:SILVER26MAY98000CE
    
    Args:
        api_key: Kite API key
        access_token: Kite access token
        strikes: List of strike prices
        symbol_base: Symbol base (e.g., "26MAY")
        future_price: Current future price (for IV calculation)
        expiry_date: Expiry date in "YYYY-MM-DD" format (for IV calculation)
    """
    option_data = {}
    
    # Calculate days to expiry
    days_to_expiry = 0
    T = 0  # Time to expiry in years
    if expiry_date:
        try:
            from datetime import datetime as dt
            exp = dt.strptime(expiry_date, "%Y-%m-%d").date()
            today = dt.now().date()
            days_to_expiry = (exp - today).days
            if days_to_expiry < 0:
                days_to_expiry = 0
            T = days_to_expiry / 365.0  # Convert to years
        except:
            days_to_expiry = 0
            T = 0
    
    try:
        kite = KiteConnect(api_key=api_key)
        kite.set_access_token(access_token)
        
        # Build symbols for all CE and PE options using MCX format
        symbols = []
        
        for strike in strikes:
            ce_symbol = f"MCX:SILVERM{symbol_base}{int(strike)}CE"
            pe_symbol = f"MCX:SILVERM{symbol_base}{int(strike)}PE"
            
            symbols.append(ce_symbol)
            symbols.append(pe_symbol)
        
        # Fetch LTP data for all options using kite.ltp
        ltp_data = kite.ltp(symbols)
        
        # Process the data
        for strike in strikes:
            ce_symbol = f"MCX:SILVERM{symbol_base}{int(strike)}CE"
            pe_symbol = f"MCX:SILVERM{symbol_base}{int(strike)}PE"
            
            # Extract LTP (last_price) from the kite.ltp response
            ce_price = 0
            pe_price = 0
            
            if ce_symbol in ltp_data:
                ce_data = ltp_data[ce_symbol]
                ce_price = ce_data.get('last_price', 0) if isinstance(ce_data, dict) else 0
            
            if pe_symbol in ltp_data:
                pe_data = ltp_data[pe_symbol]
                pe_price = pe_data.get('last_price', 0) if isinstance(pe_data, dict) else 0
            
            combined_premium = ce_price + pe_price
            
            # Calculate combined premium percentage (relative to 4 lakh INR = 400000)
            combined_iv_pct = 0
            if combined_premium > 0:
                combined_iv_pct = (combined_premium / 400000) * 100
            
            # Calculate CE and PE Implied Volatility using Black-Scholes reverse (Newton-Raphson method)
            # This finds the volatility that matches the observed option price
            ce_iv = 0
            pe_iv = 0
            
            if future_price > 0 and T > 0:
                # For CE (Call option)
                if ce_price > 0:
                    ce_iv = calculate_implied_volatility(
                        option_price=ce_price,
                        S=future_price,
                        K=strike,
                        T=T,
                        r=0.05,
                        option_type='call'
                    )
                
                # For PE (Put option)
                if pe_price > 0:
                    pe_iv = calculate_implied_volatility(
                        option_price=pe_price,
                        S=future_price,
                        K=strike,
                        T=T,
                        r=0.05,
                        option_type='put'
                    )
            
            option_data[strike] = {
                'ce_price': ce_price,
                'pe_price': pe_price,
                'combined': combined_premium,
                'combined_pct': combined_iv_pct,
                'ce_iv': ce_iv,  # Calculated using Brenner-Subrahmanyam formula
                'pe_iv': pe_iv,  # Calculated using Brenner-Subrahmanyam formula
            }
    except Exception as e:
        st.warning(f"Could not fetch option chain data: {str(e)}")
    
    return option_data

# Generate payoff chart
def generate_payoff_chart(strategy_data, current_price, factor=1.0, title="Combined Payoff"):
    """
    Generate interactive payoff chart using Plotly with compact triangle shape
    """
    if not strategy_data:
        return None
    
    call_strike = strategy_data['call_strike']
    put_strike = strategy_data['put_strike']
    total_premium = strategy_data['total_premium']
    total_avg_price = strategy_data.get('total_avg_price', 0)
    quantity = strategy_data['call_quantity']
    multiplier = 5
    
    # Apply factor to average price for breakeven calculation
    adjusted_avg_price = total_avg_price * factor
    
    # Calculate breakeven points: Strike +/- (Total Average Price * Factor)
    upper_breakeven = call_strike + adjusted_avg_price
    lower_breakeven = put_strike - adjusted_avg_price
    
    # Create tighter price range for compact triangle (like reference image)
    strike = (call_strike + put_strike) / 2
    
    # Lower range: compact
    lower_buffer = (strike - lower_breakeven) * 0.15  # Tighter buffer
    lower_range = np.linspace(lower_breakeven - lower_buffer, strike, 60)
    
    # Upper range: compact
    upper_buffer = (upper_breakeven - strike) * 0.15  # Tighter buffer
    upper_range = np.linspace(strike, upper_breakeven + upper_buffer, 60)
    
    # Combine ranges
    price_range = np.concatenate([lower_range, upper_range[1:]])  # Avoid duplicate at strike
    payoffs = [calculate_payoff(p, strategy_data) for p in price_range]
    
    # Create figure
    fig = go.Figure()
    
    # Add payoff line
    fig.add_trace(go.Scatter(
        x=price_range,
        y=payoffs,
        mode='lines',
        name='Payoff',
        line=dict(color='#00ff00', width=3),
        fill='tozeroy',
        fillcolor='rgba(0, 255, 0, 0.3)',
    ))
    
    # Add zero line (break-even)
    fig.add_hline(y=0, line_dash="dash", line_color="#ffff00", line_width=1.5, 
                  annotation_text="Break-even", annotation_position="right")
    
    # Mark current price
    if current_price > 0:
        current_payoff = calculate_payoff(current_price, strategy_data)
        fig.add_vline(
            x=current_price,
            line_dash="dash",
            line_color="#00ccff",
            line_width=1.5,
            annotation_text=f"Current: {current_price:,.0f}",
            annotation_position="top left"
        )
        fig.add_trace(go.Scatter(
            x=[current_price],
            y=[current_payoff],
            mode='markers+text',
            marker=dict(size=10, color='#00ccff', symbol='circle'),
            text=[f'₹{current_payoff:,.0f}'],
            textposition='top center',
            textfont=dict(size=11, color='#00ccff'),
            showlegend=False
        ))
    
    # Mark strikes with brighter lines (only if different)
    if call_strike == put_strike:
        fig.add_vline(x=call_strike, line_dash="dot", line_color="#ff9900", line_width=2, opacity=0.7,
                      annotation_text="ATM", annotation_position="bottom")
    else:
        fig.add_vline(x=call_strike, line_dash="dot", line_color="#00ff00", line_width=1.5, opacity=0.6)
        fig.add_vline(x=put_strike, line_dash="dot", line_color="#ff6b6b", line_width=1.5, opacity=0.6)
    
    # Format layout - more compact
    fig.update_layout(
        title=dict(text=title, font=dict(size=18, color='#00ff00', family='Arial')),
        xaxis_title="Spot Price (Silver Points)",
        yaxis_title="Payoff (₹)",
        xaxis=dict(
            showgrid=True, 
            gridwidth=0.5, 
            gridcolor='rgba(100, 100, 100, 0.2)',
            tickfont=dict(size=11, color='#ffffff'),
            title_font=dict(size=12, color='#ffffff'),
        ),
        yaxis=dict(
            showgrid=True, 
            gridwidth=0.5, 
            gridcolor='rgba(100, 100, 100, 0.2)',
            tickfont=dict(size=11, color='#ffffff'),
            title_font=dict(size=12, color='#ffffff'),
        ),
        template="plotly_dark",
        hovermode="x unified",
        height=420,
        plot_bgcolor='rgba(20, 20, 20, 0.9)',
        paper_bgcolor='rgba(10, 10, 10, 1)',
        font=dict(size=9, color='#ffffff', family='Arial'),
        margin=dict(l=50, r=50, t=60, b=50),
    )
    
    # Update hover template for better readability
    fig.update_traces(
        hovertemplate='<b>Price: ₹%{x:,.0f}</b><br>Payoff: ₹%{y:,.0f}<extra></extra>',
        selector=dict(name='Payoff')
    )
    
    return fig

# ==================== CREATE MINI COMPACT CHART ====================
def create_mini_price_chart(entry_price, current_price, ce_premium, pe_premium, account_name):
    """
    Create a compact mini chart showing price movement
    """
    try:
        # Create simple range data
        price_range = np.linspace(entry_price - 5000, entry_price + 5000, 50)
        
        # Calculate payoff based on entry vs current prices
        ce_payoff = (entry_price - price_range) * 5  # 5 is MCX multiplier
        pe_payoff = (price_range - entry_price) * 5
        combined_payoff = ce_payoff + pe_payoff
        
        fig = go.Figure()
        
        # Add combined payoff line
        fig.add_trace(go.Scatter(
            x=price_range,
            y=combined_payoff,
            mode='lines',
            name='Payoff',
            line=dict(color='#ffaa00', width=3),
            fill='tozeroy',
            fillcolor='rgba(255, 170, 0, 0.1)'
        ))
        
        # Add current price marker
        fig.add_vline(
            x=current_price,
            line_dash="dash",
            line_color="#00ff00",
            annotation_text="Now",
            annotation_position="top",
            annotation_font_color="#00ff00"
        )
        
        fig.update_layout(
            title=f"📊 {account_name} - Price Payoff",
            xaxis_title="Future Price",
            yaxis_title="P&L (₹)",
            hovermode='x unified',
            plot_bgcolor='#000000',
            paper_bgcolor='#000000',
            font=dict(color='#ffffff'),
            margin=dict(l=30, r=30, t=40, b=30),
            height=250,
            showlegend=False
        )
        
        fig.update_xaxes(showgrid=True, gridwidth=1, gridcolor='#333333')
        fig.update_yaxes(showgrid=True, gridwidth=1, gridcolor='#333333')
        
        return fig
    except Exception as e:
        print(f"Error creating mini chart: {str(e)}")
        return None

# ==================== DISPLAY ACCOUNT DASHBOARD ====================
def display_account_dashboard(account, config, account_name, future_price, global_factor=None, global_dte=None):
    """
    Display dashboard for a single account
    
    Args:
        account: Account dictionary with api_key, access_token, positions, etc.
        config: Full config dictionary
        account_name: Account name for display
        future_price: Current future price
        global_factor: Optional - global factor value for consistency across pair cards
        global_dte: Optional - global DTE value for consistency across pair cards
    """
    api_key = account.get("api_key", "")
    access_token = account.get("access_token", "")
    positions = account.get("positions", [])
    silver_data = account.get("silver_data", {})
    
    # Initialize session state for this account if not exists
    if account_name not in st.session_state.breakeven_breach_triggered:
        st.session_state.breakeven_breach_triggered[account_name] = False
    if account_name not in st.session_state.upper_breakeven_breach:
        st.session_state.upper_breakeven_breach[account_name] = False
    if account_name not in st.session_state.lower_breakeven_breach:
        st.session_state.lower_breakeven_breach[account_name] = False
    if account_name not in st.session_state.breach_price:
        st.session_state.breach_price[account_name] = 0
    
    # Get silver data for this account
    current_future = silver_data.get("current_future")
    option_base = silver_data.get("option_base", "")
    expiry_date = silver_data.get("expiry_date", "2026-05-28")
    
    if not access_token:
        st.warning(f"⚠️ {account_name}: Please login first")
        return
    
    if not positions:
        st.info(f"ℹ️ {account_name}: No positions found")
        return
    
    # Fetch live LTP from Kite API for current_future (account-specific)
    if api_key and current_future:
        future_price = fetch_kite_ltp(api_key, access_token, current_future)
    
    strategy_data = extract_strategy_data(positions)
    if not strategy_data:
        st.info(f"ℹ️ {account_name}: No strategy data found")
        return
    
    original_ce_strike = strategy_data['call_strike']
    original_pe_strike = strategy_data['put_strike']
    
    # Get CE and PE average prices from positions
    ce_position = [p for p in positions if 'CE' in p.get('tradingsymbol', '')][0]
    pe_position = [p for p in positions if 'PE' in p.get('tradingsymbol', '')][0]
    
    ce_avg_price = ce_position.get('average_price', 0)
    pe_avg_price = pe_position.get('average_price', 0)
    ce_sell_value = ce_position.get('sell_value', 0)
    pe_sell_value = pe_position.get('sell_value', 0)
    ce_qty = abs(ce_position.get('quantity', 1))
    
    # Calculate factor and shift
    shift_info = calculate_factor_and_shift(
        future_price, 
        original_ce_strike, 
        original_pe_strike,
        ce_avg_price,
        pe_avg_price,
        expiry_date,
        global_factor=global_factor,
        global_dte=global_dte
    )
    
    # Fetch live LTP for both options
    ce_symbol = ce_position.get("tradingsymbol", "")
    pe_symbol = pe_position.get("tradingsymbol", "")
    ce_exchange = ce_position.get("exchange", "")
    pe_exchange = pe_position.get("exchange", "")
    
    ce_ltp = 0
    pe_ltp = 0
    try:
        kite = KiteConnect(api_key=api_key)
        kite.set_access_token(access_token)
        ce_ltp_data = kite.ltp(f"{ce_exchange}:{ce_symbol}")
        ce_ltp = ce_ltp_data.get(f"{ce_exchange}:{ce_symbol}", {}).get("last_price", 0)
        pe_ltp_data = kite.ltp(f"{pe_exchange}:{pe_symbol}")
        pe_ltp = pe_ltp_data.get(f"{pe_exchange}:{pe_symbol}", {}).get("last_price", 0)
    except:
        pass
    
    # Calculate P&L
    ce_pnl, _ = calculate_pnl_and_change(ce_position, ce_ltp)
    pe_pnl, _ = calculate_pnl_and_change(pe_position, pe_ltp)
    pair_pnl = ce_pnl + pe_pnl
    
    # Combined Premium Current
    combined_current = (ce_ltp + pe_ltp) if (ce_ltp > 0 or pe_ltp > 0) else (ce_avg_price + pe_avg_price)
    combined_entry = ce_sell_value + pe_sell_value
    
    # Display Combined Pair Section with custom styling and mini chart
    pair_html = f"""
    <div style='background: #000000; 
                border: 1px solid #ffaa00; border-radius: 15px; padding: 15px; margin: 10px 0;'>
        
        <div style='text-align: center; padding-top: 12px;'>
           <div style='color: {"#00ff00 !important" if pair_pnl >= 0 else "#ff6b6b !important"}; font-size: 34px; font-weight: bold;'>
                {pair_pnl:+,.0f} ₹
            </div>
        </div>
        <div style='text-align: center; font-size: 20px; font-weight: bold; color: #ffaa00; margin-bottom: 12px;'>
            💼 Pair 1 | Qty {int(ce_qty)}
        </div>
        
        <div style='display: grid; grid-template-columns: 1fr 1fr; gap: 15px; margin-bottom: 15px;'>
            
            <div style='background: #000000; border: 1px solid #00ff00; border-radius: 10px; padding: 10px;'>
                <div style='font-size: 16px; font-weight: bold; color: #00ff00; margin-bottom: 8px;'>
                    📈 CE {int(original_ce_strike):,}
                </div>
                <div style='color: {"#00ff00" if ce_pnl >= 0 else "#ff6b6b"}; font-size: 16px; font-weight: bold; margin-bottom: 6px;'>
                    {ce_pnl:+,.0f}
                </div>
                <div style='display: grid; grid-template-columns: 1fr 1fr; gap: 8px; font-size: 13px;'>
                    <div>
                        <div style='color: #aaa;'>Entry</div>
                        <div style='color: #ffaa00; font-weight: bold;'>{ce_avg_price:,.0f}</div>
                    </div>
                    <div>
                        <div style='color: #aaa;'>Current</div>
                        <div style='color: {"#00ff00" if ce_ltp <= ce_avg_price else "#ff6b6b"}; font-weight: bold;'>{ce_ltp:,.0f}</div>
                    </div>
                </div>
            </div>
            
            <div style='background: #000000; border: 1px solid #ff6b6b; border-radius: 10px; padding: 10px;'>
                <div style='font-size: 16px; font-weight: bold; color: #ff6b6b; margin-bottom: 8px;'>
                    📉 PE {int(original_pe_strike):,}
                </div>
                <div style='color: {"#00ff00" if pe_pnl >= 0 else "#ff6b6b"}; font-size: 16px; font-weight: bold; margin-bottom: 6px;'>
                    {pe_pnl:+,.0f}
                </div>
                <div style='display: grid; grid-template-columns: 1fr 1fr; gap: 8px; font-size: 13px;'>
                    <div>
                        <div style='color: #aaa;'>Entry</div>
                        <div style='color: #ffaa00; font-weight: bold;'>{pe_avg_price:,.0f}</div>
                    </div>
                    <div>
                        <div style='color: #aaa;'>Current</div>
                        <div style='color: {"#00ff00" if pe_ltp <= pe_avg_price else "#ff6b6b"}; font-weight: bold;'>{pe_ltp:,.0f}</div>
                    </div>
                </div>
            </div>
            
        </div>
        
        <div style='background: #000000; border: 1px solid #444; border-radius: 8px; padding: 12px; margin-bottom: 12px; display: grid; grid-template-columns: repeat(3, 1fr); gap: 12px;'>
            <div style='text-align: center;'>
                <div style='color: #aaa; font-size: 11px; margin-bottom: 4px;'>💰 Combined Premium</div>
                <div style='color: #ffaa00; font-size: 16px; font-weight: bold;'>{combined_entry:,.0f}</div>
                <div style='color: #888; font-size: 10px; margin-top: 2px;'>{ce_avg_price:,.0f} + {pe_avg_price:,.0f}</div>
            </div>
            <div style='text-align: center;'>
                <div style='color: #aaa; font-size: 11px; margin-bottom: 4px;'>🎯 CE Shift Trigger</div>
                <div style='color: #00ccff; font-size: 14px; font-weight: bold;'>{shift_info['ce_trigger']:,.0f}</div>
                <div style='color: #888; font-size: 10px; margin-top: 2px;'>Shift: {shift_info['shift_amount']:,.0f}</div>
            </div>
            <div style='text-align: center;'>
                <div style='color: #aaa; font-size: 11px; margin-bottom: 4px;'>🎯 PE Shift Trigger</div>
                <div style='color: #00ccff; font-size: 14px; font-weight: bold;'>{shift_info['pe_trigger']:,.0f}</div>
                <div style='color: #888; font-size: 10px; margin-top: 2px;'>Shift: {shift_info['shift_amount']:,.0f}</div>
            </div>
        </div>
        
        <div style='display: grid; grid-template-columns: 1fr 1fr; gap: 12px; margin-bottom: 12px;'>
            <div style='background: #000000; border: 1px solid #ffaa00; border-radius: 8px; padding: 10px; text-align: center;'>
                <div style='color: #aaa; font-size: 11px; margin-bottom: 4px;'>⏱️ Factor (DTE)</div>
                <div style='color: #ffaa00; font-size: 16px; font-weight: bold;'>{shift_info['factor']:.2f}</div>
                <div style='color: #888; font-size: 10px; margin-top: 2px;'>{shift_info['dte']} days left</div>
            </div>
            <div style='background: #000000; border: 1px solid {"#00ff00" if not shift_info["shift_needed"] else "#ffaa00"}; border-radius: 8px; padding: 10px; text-align: center;'>
                <div style='color: #aaa; font-size: 11px; margin-bottom: 4px;'>📍 Current Status</div>
                <div style='color: {"#00ff00" if not shift_info["shift_needed"] else "#ffaa00"}; font-size: 14px; font-weight: bold;'>
                    {"🟢 HOLD" if not shift_info["shift_needed"] else f'{"🟠 SHIFT UP" if shift_info["shift_direction"] == "SHIFT_UP" else "🔴 SHIFT DOWN"}'}
                </div>
            </div>
        </div>
        
        
    </div>
    """
    st.html(pair_html)
    
    # Return the pair P&L for use in combined calculations
    return pair_pnl


# Function to create P&L table for different price points
# Helper function to get first name from profile
def get_account_display_name(account):
    """Extract first name from account profile"""
    profile = account.get('profile', {})
    profile_name = profile.get('name', 'Account')
    first_name = profile_name.split()[0] if profile_name else 'Account'
    return first_name

def create_pnl_table_data(strategy_data):
    """
    Create P&L table data for different future prices at 5K increments
    Returns list of dicts with Price and Combined P&L columns
    """
    if not strategy_data:
        return []
    
    # Get strike prices
    call_strike = strategy_data['call_strike']
    put_strike = strategy_data['put_strike']
    center_strike = (call_strike + put_strike) / 2
    
    # Round to nearest 5000 for center
    center_strike = round(center_strike / 5000) * 5000
    
    # Generate prices at 5K increments: center ± 30000 (6 steps each side)
    prices = []
    for i in range(-6, 7):
        prices.append(center_strike + (i * 5000))
    
    pnl_data = []
    for price in prices:
        pnl = calculate_payoff(price, strategy_data)
        pnl_data.append({
            "Price": int(price),
            "P&L": int(pnl),
            "P&L_Value": pnl  # for sorting and formatting
        })
    return pnl_data

if "config" not in st.session_state:
    st.session_state.config = load_config()

# Initialize breakeven breach tracking (per account)
if "breakeven_breach_triggered" not in st.session_state:
    st.session_state.breakeven_breach_triggered = {}
if "upper_breakeven_breach" not in st.session_state:
    st.session_state.upper_breakeven_breach = {}
if "lower_breakeven_breach" not in st.session_state:
    st.session_state.lower_breakeven_breach = {}
if "breach_price" not in st.session_state:
    st.session_state.breach_price = {}

# Initialize victory milestone tracking (global - for both accounts combined)
if "victory_milestone_reached" not in st.session_state:
    st.session_state.victory_milestone_reached = False
if "victory_milestone_pnl" not in st.session_state:
    st.session_state.victory_milestone_pnl = 0
if "victory_milestone_time" not in st.session_state:
    st.session_state.victory_milestone_time = 0
if "test_sound_triggered" not in st.session_state:
    st.session_state.test_sound_triggered = False
if "test_sound_time" not in st.session_state:
    st.session_state.test_sound_time = 0

# Initialize auto-refresh timer (every 5 minutes = 300 seconds)
if "last_refresh_time" not in st.session_state:
    st.session_state.last_refresh_time = time.time()

config = st.session_state.config
api_key = config.get("api_key", "")
secret_key = config.get("secret_key", "")
access_token = config.get("access_token", "")
profile = config.get("profile", {})
positions = config.get("positions", [])

# Handle new multi-account format - convert old format to new if needed
if "accounts" not in config:
    # Old format - convert to new format
    config["accounts"] = [{
        "name": "Account 1",
        "api_key": api_key,
        "secret_key": secret_key,
        "access_token": access_token,
        "positions": positions,
        "profile": profile,
        "silver_data": config.get("silver_data", {})
    }]
    st.session_state.config = config
    save_config(config)

accounts = config.get("accounts", [])


# Streamlit page config
st.set_page_config(page_title="Silver Trading App", layout="wide", initial_sidebar_state="expanded")

# ==================== COMPREHENSIVE DARK THEME CSS ====================
st.markdown("""
<style>
    /* Remove all default padding and margins for full-screen layout */
    [data-testid="stAppViewContainer"] {
        padding: 0 !important;
        margin: 0 !important;
    }
    
    .main {
        padding: 0 !important;
        margin: 0 !important;
        background-color: #000000 !important;
    }
    
    [data-testid="stHeader"] {
        padding: 0 !important;
        margin: 0 !important;
        background-color: #000000 !important;
    }
    
    [data-testid="stSidebar"] {
        background-color: #000000 !important;
    }
    
    body, html {
        padding: 0 !important;
        margin: 0 !important;
    }
    
    /* Text colors - ensure visibility */
    body, p, span, div, label, h1, h2, h3, h4, h5, h6 {
        color: #ffffff !important;
    }
    
    /* Headers */
    h1, h2, h3, h4, h5, h6 {
        color: #ffaa00 !important;
        font-weight: bold !important;
    }
    
    /* Input fields styling */
    input, textarea, select {
        background-color: #1a1a1a !important;
        color: #ffffff !important;
        border: 1px solid #444 !important;
    }
    
    input::placeholder, textarea::placeholder {
        color: #888 !important;
    }
    
    input:focus, textarea:focus, select:focus {
        background-color: #262626 !important;
        color: #ffffff !important;
        border: 1px solid #ffaa00 !important;
        box-shadow: 0 0 10px rgba(255, 170, 0, 0.3) !important;
    }
    
    /* Buttons styling */
    button {
        background-color: #ffaa00 !important;
        color: #000000 !important;
        border: 1px solid #ffaa00 !important;
        font-weight: bold !important;
    }
    
    button:hover {
        background-color: #ff8c00 !important;
        border: 1px solid #ff8c00 !important;
    }
    
    button[data-baseweb="button"] {
        background-color: #ffaa00 !important;
        color: #000000 !important;
    }
    
    /* Primary buttons */
    [data-testid="stButton"] button {
        background-color: #ffaa00 !important;
        color: gold !important;
        border: 1px solid gold !important;
    }
    
    /* Selectbox and dropdowns */
    [data-baseweb="select"] {
        background-color: #1a1a1a !important;
    }
    
    [data-baseweb="select"] div {
        background-color: #1a1a1a !important;
        color: #ffffff !important;
        border: 1px solid #444 !important;
    }
    
    /* Text input */
    [data-baseweb="input"] input {
        background-color: #1a1a1a !important;
        color: #ffffff !important;
        border: 1px solid #444 !important;
    }
    
    /* Labels */
    label {
        color: #ffffff !important;
        font-weight: 500 !important;
    }
    
    /* Messages and alerts */
    [data-testid="stAlert"] {
        background-color: #1a1a1a !important;
        border: 1px solid #444 !important;
    }
    
    .stAlert-info {
        background-color: #001f3f !important;
        border: 1px solid #0074d9 !important;
    }
    
    .stAlert-success {
        background-color: #003300 !important;
        border: 1px solid #00ff00 !important;
    }
    
    .stAlert-warning {
        background-color: #3f2f00 !important;
        border: 1px solid #ffaa00 !important;
    }
    
    .stAlert-error {
        background-color: #3f0000 !important;
        border: 1px solid #ff6b6b !important;
    }
    
    /* Expander */
    [data-testid="stExpander"] {
        background-color: #1a1a1a !important;
        border: 1px solid #444 !important;
    }
    
    /* Tab styling */
    [data-testid="stTabs"] {
        background-color: #000000 !important;
    }
    
    /* Divider */
    hr {
        border: 1px solid #444 !important;
    }
    
    /* Metric styling */
    [data-testid="metric-container"] {
        background-color: #1a1a1a !important;
        border: 1px solid #444 !important;
    }
    
    /* JSON viewer */
    [data-testid="stJson"] {
        background-color: #1a1a1a !important;
        color: #ffffff !important;
    }
    
    /* Calendar styling */
    [data-baseweb="datepicker"] {
        background-color: #1a1a1a !important;
    }
    
    [data-baseweb="datepicker"] input {
        background-color: #1a1a1a !important;
        color: #ffffff !important;
        border: 1px solid #444 !important;
    }
    
    /* Calendar popup */
    [data-baseweb="popover"] {
        background-color: #1a1a1a !important;
    }
    
    [data-baseweb="popover"] div {
        background-color: #1a1a1a !important;
        color: #ffffff !important;
    }
    
    /* Date picker calendar */
    [role="dialog"] {
        background-color: #1a1a1a !important;
    }
    
    /* Dropdown/Select styling */
    [data-baseweb="select"] {
        background-color: #1a1a1a !important;
    }
    
    [data-baseweb="select"] > div {
        background-color: #1a1a1a !important;
        color: #ffffff !important;
        border: 1px solid #444 !important;
    }
    
    /* Listbox for dropdowns */
    [data-baseweb="listbox"] {
        background-color: #1a1a1a !important;
    }
    
    [data-baseweb="listbox"] div {
        background-color: #1a1a1a !important;
        color: #ffffff !important;
    }
    
    [data-baseweb="listbox"] li {
        background-color: #1a1a1a !important;
        color: #ffffff !important;
    }
    
    [data-baseweb="listbox"] li:hover {
        background-color: #262626 !important;
        color: #ffaa00 !important;
    }
    
    /* Dataframe styling */
    [data-testid="stDataFrame"] {
        background-color: #1a1a1a !important;
    }
    
    [data-testid="stDataFrame"] table {
        background-color: #1a1a1a !important;
        color: #ffffff !important;
    }
    
    [data-testid="stDataFrame"] thead {
        background-color: #262626 !important;
        color: #ffaa00 !important;
    }
    
    [data-testid="stDataFrame"] tbody tr {
        background-color: #1a1a1a !important;
        border-color: #444 !important;
    }
    
    [data-testid="stDataFrame"] tbody tr:hover {
        background-color: #262626 !important;
    }
</style>
""", unsafe_allow_html=True)

# ==================== AUTO-REFRESH SCRIPT (Every 5 Minutes) ====================
st.markdown("""
<script>
    // Auto-refresh the page every 5 minutes (300000 milliseconds = 300 seconds)
    const refreshInterval = 300000; // 5 minutes in milliseconds
    
    // Set the auto-refresh timeout
    let autoRefreshTimer = setTimeout(function() {
        console.log('Auto-refresh triggered at', new Date().toLocaleTimeString());
        // Force a complete page reload, bypassing the cache
        window.location.href = window.location.href;
    }, refreshInterval);
    
    // Store the refresh interval in sessionStorage for persistence
    window.sessionStorage.setItem('refreshInterval', refreshInterval);
    window.sessionStorage.setItem('lastRefreshTime', new Date().getTime());
    
    console.log('Auto-refresh enabled: Page will refresh every 5 minutes (300 seconds)');
    console.log('Next refresh at:', new Date(Date.now() + refreshInterval).toLocaleTimeString());
</script>
""", unsafe_allow_html=True)

# Top Navigation - Enhanced Styling
st.set_page_config(page_title="Silver Quant Dashboard", layout="wide")

# Custom CSS for navigation bar - minimal design with text-link style buttons
st.markdown("""
<style>
    /* Remove orange background from all buttons in the first horizontal block */
    [data-testid="stHorizontalBlock"]:first-of-type button {
        background-color: transparent !important;
        border: none !important;
        border-radius: 0 !important;
        color: #ffffff !important;
        font-size: 15px !important;
        font-weight: 500 !important;
        padding: 0 30px !important;
        cursor: pointer !important;
        text-decoration: none !important;
        box-shadow: none !important;
        margin: 0 !important;
        height: auto !important;
        min-height: auto !important;
        line-height: normal !important;
    }
    
    [data-testid="stHorizontalBlock"]:first-of-type button:hover {
        color: #FFA500 !important;
        background-color: transparent !important;
        border: none !important;
        box-shadow: none !important;
    }
    
    [data-testid="stHorizontalBlock"]:first-of-type button:active {
        color: #FFA500 !important;
        background-color: transparent !important;
        box-shadow: none !important;
    }
    
    [data-testid="stHorizontalBlock"]:first-of-type button:focus {
        box-shadow: none !important;
        outline: none !important;
    }
    
    /* Style the container holding the buttons */
    [data-testid="stHorizontalBlock"]:first-of-type {
        padding: 0 !important;
        margin: 0 !important;
        border-radius: 0 !important;
        display: flex !important;
        justify-content: center !important;
        gap: 0 !important;
    }
    
    /* Remove padding from columns in navigation */
    [data-testid="stHorizontalBlock"]:first-of-type [data-testid="column"] {
        padding: 0 !important;
        margin: 0 !important;
    }
</style>
""", unsafe_allow_html=True)

# Create minimal navigation bar with buttons styled as text links
col_nav1, col_nav2, col_nav3, col_nav4 = st.columns(4, gap="small")

with col_nav1:
    if st.button("Dashboard", key="nav_dashboard", use_container_width=False):
        st.session_state.current_page = "Dashboard"
        st.rerun()

with col_nav2:
    if st.button("Login", key="nav_login", use_container_width=False):
        st.session_state.current_page = "Login"
        st.rerun()

with col_nav3:
    if st.button("Config", key="nav_config", use_container_width=False):
        st.session_state.current_page = "Config Manager"
        st.rerun()

with col_nav4:
    if st.button("Refresh", key="nav_refresh", use_container_width=False):
        st.cache_data.clear()
        st.rerun()


# Initialize current page in session state
if "current_page" not in st.session_state:
    st.session_state.current_page = "Dashboard"

page = st.session_state.current_page

# ==================== DASHBOARD ====================
if page == "Dashboard":
    
    # ==================== AUTO-FETCH POSITIONS FOR LOGGED-IN ACCOUNTS ====================
    # Fetch live positions for any logged-in account that doesn't have positions or as refresh
    for idx, account in enumerate(accounts):
        if account.get("access_token") and account.get("api_key"):
            try:
                kite = KiteConnect(api_key=account.get("api_key"))
                kite.set_access_token(account.get("access_token"))
                
                # Fetch positions
                positions_data = kite.positions()
                net_positions = positions_data.get("net", []) if positions_data else []
                
                # Format positions
                formatted_positions = []
                for pos in net_positions:
                    formatted_positions.append({
                        "tradingsymbol": pos.get("tradingsymbol", ""),
                        "exchange": pos.get("exchange", ""),
                        "instrument_token": pos.get("instrument_token", 0),
                        "quantity": pos.get("quantity", 0),
                        "buy_value": pos.get("buy_value", 0),
                        "sell_value": pos.get("sell_value", 0),
                        "average_price": pos.get("average_price", 0)
                    })
                
                # Update positions in account
                if formatted_positions != account.get("positions", []):
                    account["positions"] = formatted_positions
                    config = st.session_state.config
                    st.session_state.config = config
                    save_config(config)
            except Exception as e:
                pass  # Silent fail - continue with cached data
    
    # Auto-update placeholder to force reruns while overlay is active
    rerun_placeholder = st.empty()
    
    # Handle overlay auto-dismiss with rerun
    if st.session_state.victory_milestone_reached:
        elapsed = time.time() - st.session_state.victory_milestone_time
        if elapsed > 5:
            st.session_state.victory_milestone_reached = False
            st.rerun()
        else:
            st.session_state._update_trigger = True
    
    if st.session_state.test_sound_triggered:
        elapsed = time.time() - st.session_state.test_sound_time
        if elapsed > 5:
            st.session_state.test_sound_triggered = False
            st.rerun()
        else:
            st.session_state._update_trigger = True
    
    # Custom CSS for dashboard styling
    st.markdown("""
    <style>
    body, html {
        background-color: #000000 !important;
    }
    .metric-card {
        background: #000000 !important;
        border: 1px solid #ffaa00;
        border-radius: 10px;
        padding: 16px;
        margin: 0;
        color: white;
        font-weight: bold;
        height: 140px;
        display: flex;
        flex-direction: column;
        justify-content: center;
        align-items: center;
        text-align: center;
        box-sizing: border-box;
    }
    .metric-value {
        font-size: 28px;
        font-weight: bold;
        margin: 8px 0;
        color: #ffaa00;
    }
    .metric-label {
        font-size: 12px;
        color: #aaa;
        margin-bottom: 4px;
    }
    .metric-subtext {
        font-size: 11px;
        color: #888;
        margin-top: 4px;
    }
    .pnl-positive {
        color: #00ff00 !important;
    }
    .positive {
        color: #00ff00;
    }
    .negative {
        color: #ff0000;
    }
    .neutral {
        color: #00ccff;
    }
    .dashboard-header {
        font-size: 36px;
        font-weight: bold;
        color: white;
        margin-bottom: 15px;
    }
    </style>
    """, unsafe_allow_html=True)
    
    # Test sound overlay handling (if triggered from nav button)
    if st.session_state.test_sound_triggered:
        elapsed_time = time.time() - st.session_state.test_sound_time
        if elapsed_time < 3:
            display_victory_overlay(0)  # Display with default message
        else:
            st.session_state.test_sound_triggered = False
            st.rerun()
    
    # Check if there are any accounts with valid access tokens
    valid_accounts = [acc for acc in accounts if acc.get("access_token")]
    
    if not valid_accounts:
        st.warning("⚠️ No accounts with valid access tokens found")
        st.info("Navigate to **Login** to log in with your accounts")
    elif len(valid_accounts) < 2:
        st.warning(f"⚠️ Only {len(valid_accounts)} account(s) logged in. Please log in Account 2 to see dual view.")
        # Show single account if only one is logged in
        account = valid_accounts[0]
        account_name = account.get("name", "Account")
        future_price = 0
        silver_data = account.get("silver_data", {})
        current_future = silver_data.get("current_future")
        if current_future and account.get("api_key"):
            future_price = fetch_kite_ltp(account.get("api_key"), account.get("access_token"), current_future)
        display_account_dashboard(account, config, account_name, future_price)
    else:
        # Get global future price (common for both accounts)
        global_future_price = 0
        first_account = valid_accounts[0]
        first_silver_data = first_account.get("silver_data", {})
        first_future = first_silver_data.get("current_future")
        if first_future and first_account.get("api_key") and first_account.get("access_token"):
            global_future_price = fetch_kite_ltp(
                first_account.get("api_key"),
                first_account.get("access_token"),
                first_future
            )
        
        # Get display names from profiles
        acc1_display_name = get_account_display_name(valid_accounts[0])
        acc2_display_name = get_account_display_name(valid_accounts[1])
        
        # Get strategy data for both accounts
        acc1_positions = valid_accounts[0].get("positions", [])
        acc2_positions = valid_accounts[1].get("positions", [])
        
        acc1_strategy = extract_strategy_data(acc1_positions) if acc1_positions else None
        acc2_strategy = extract_strategy_data(acc2_positions) if acc2_positions else None
        
        # Calculate metrics for cards (before displaying pair cards)
        if acc1_strategy and acc2_strategy:
            
            # Add comprehensive styling for the layout
            st.markdown("""
            <style>
            .account-container {
                border: 1px solid #D4A574;
                border-radius: 8px;
                padding: 15px;
                background-color: #000000;
                margin: 15px 0;
            }
            
            .account-title {
                color: #D4A574;
                font-size: 18px;
                font-weight: bold;
                margin-bottom: 15px;
                text-align: center;
                padding-bottom: 10px;
            }
            
            .account-content {
                display: grid;
                grid-template-columns: 1fr 1fr;
                gap: 15px;
                align-items: stretch;
            }
            
            .chart-wrapper {
                display: flex;
                flex-direction: column;
                justify-content: center;
            }
            
            .table-wrapper {
                display: flex;
                flex-direction: column;
                height: 100%;
                min-height: 420px;
            }
            
            .table-container {
                height: 420px !important;
                min-height: 420px !important;
                overflow-y: auto;
                border: 1px solid #D4A574;
                border-radius: 5px;
                background-color: #000000;
                flex: 1;
            }
            
            .pnl-table-styled {
                width: 100%;
                border-collapse: collapse;
                background-color: #000000;
                border: none;
            }
            
            .pnl-table-styled thead {
                background-color: #000000;
                position: sticky;
                top: 0;
                z-index: 10;
            }
            
            .pnl-table-styled th {
                background-color: #000000;
                color: #D4A574;
                border: 1px solid #D4A574;
                padding: 12px;
                text-align: center;
                font-weight: bold;
                font-size: 13px;
            }
            
            .pnl-table-styled td {
                border: 1px solid #D4A574;
                padding: 10px;
                text-align: center;
                background-color: #000000;
                color: #ffffff;
                font-size: 12px;
            }
            
            .pnl-table-styled tbody tr:hover td {
                background-color: #1a1a1a;
            }
            
            .pnl-positive {
                color: #00FF00 !important;
                font-weight: bold;
                background-color: rgba(0, 255, 0, 0.2);
                border-radius: 4px;
                padding: 8px 6px !important;
                text-shadow: 0 0 8px rgba(0, 255, 0, 0.5);
            }
            
            .pnl-negative {
                color: #FF3333 !important;
                font-weight: bold;
                background-color: rgba(255, 51, 51, 0.2);
                border-radius: 4px;
                padding: 8px 6px !important;
                text-shadow: 0 0 8px rgba(255, 51, 51, 0.5);
            }
            
            /* Scrollbar styling */
            .table-container::-webkit-scrollbar {
                width: 6px;
            }
            
            .table-container::-webkit-scrollbar-track {
                background: #000000;
            }
            
            .table-container::-webkit-scrollbar-thumb {
                background: #D4A574;
                border-radius: 3px;
            }
            
            .table-container::-webkit-scrollbar-thumb:hover {
                background: #FFC700;
            }
            
            .accounts-grid {
                display: grid;
                grid-template-columns: 1fr 1fr;
                gap: 20px;
            }
            
            .metric-card {
                border: 1px solid #D4A574;
                border-radius: 8px;
                padding: 20px;
                background-color: #000000;
                text-align: center;
                display: flex;
                flex-direction: column;
                justify-content: center;
                align-items: center;
                min-height: 100px;
            }
            
            .metric-label {
                color: #D4A574;
                font-size: 14px;
                font-weight: bold;
                margin-bottom: 10px;
                letter-spacing: 1px;
            }
            
            .metric-value {
                color: #ffffff;
                font-size: 28px;
                font-weight: bold;
                margin-bottom: 5px;
            }
            
            .metric-subtext {
                color: #A0A0A0;
                font-size: 12px;
            }
            </style>
            """, unsafe_allow_html=True)
            
            # Get current future price from global_future_price
            current_future_price = global_future_price
            
            # Calculate global factor and days remaining ONCE (for consistency across all pair cards and tiles)
            from datetime import datetime as dt
            global_factor = 0.8
            global_dte = 0
            try:
                option_base = valid_accounts[0].get("silver_data", {}).get("option_base", "")
                
                # Try to get expiry_date from option_expiry_mapping in config
                option_expiry_mapping = config.get("option_expiry_mapping", {})
                if option_base and option_base in option_expiry_mapping:
                    expiry_date_str = option_expiry_mapping[option_base]
                else:
                    # Fallback to direct expiry_date in silver_data
                    expiry_date_str = valid_accounts[0].get("silver_data", {}).get("expiry_date", "2026-05-28")
                
                # Use the centralized factor/dte calculation
                factor_dte_data = calculate_factor_and_dte(expiry_date_str)
                global_factor = factor_dte_data['factor']
                global_dte = factor_dte_data['dte']
            except Exception as e:
                print(f"Error calculating global factor/dte: {str(e)}")
                global_factor = 0.8
                global_dte = 0
            
            # Display placeholder metric cards (will show P&L after pair cards are loaded)
            st.markdown("", unsafe_allow_html=True)
            card1, card2, card3, card4 = st.columns(4)
            
            with card1:
                st.markdown(f"""
                <div class="metric-card">
                    <div class="metric-label">Current Future Price</div>
                    <div class="metric-value">₹{current_future_price:,.0f}</div>
                    <div class="metric-subtext">MCX Silver</div>
                </div>
                """, unsafe_allow_html=True)
            
            with card2:
                st.markdown(f"""
                <div class="metric-card">
                    <div class="metric-label">Factor & Days</div>
                    <div class="metric-value">{global_factor}</div>
                    <div class="metric-subtext">{global_dte} days remaining</div>
                </div>
                """, unsafe_allow_html=True)
            
            # Placeholder for P&L cards (will be updated after pair cards) - using column context
            with card3:
                metric_col3_placeholder = st.empty()
            
            with card4:
                metric_col4_placeholder = st.empty()
            
            with metric_col3_placeholder:
                st.markdown("""
                <div class="metric-card">
                    <div class="metric-label">Total P&L (Both Accounts)</div>
                    <div class="metric-value pnl-positive">+₹0</div>
                    <div class="metric-subtext">Combined Position</div>
                </div>
                """, unsafe_allow_html=True)
            
            with metric_col4_placeholder:
                st.markdown(f"""
                <div class="metric-card">
                    <div class="metric-label">Account Summary</div>
                    <div class="metric-value">2</div>
                    <div class="metric-subtext">4 Total Positions</div>
                </div>
                """, unsafe_allow_html=True)
            
            st.markdown("<br>", unsafe_allow_html=True)
        
        # Main Dashboard - Two accounts side by side
        pair_col1, pair_col2 = st.columns(2)
        
        with pair_col1:
            st.markdown(f"<div style='text-align: center; font-size: 16px; font-weight: bold; color: #00ff00; margin-bottom: 10px;'>📊 {acc1_display_name}</div>", unsafe_allow_html=True)
            acc1_pnl = display_account_dashboard(valid_accounts[0], config, acc1_display_name, global_future_price, global_factor=global_factor, global_dte=global_dte)
        
        with pair_col2:
            st.markdown(f"<div style='text-align: center; font-size: 16px; font-weight: bold; color: #ff6b6b; margin-bottom: 10px;'>📊 {acc2_display_name}</div>", unsafe_allow_html=True)
            acc2_pnl = display_account_dashboard(valid_accounts[1], config, acc2_display_name, global_future_price, global_factor=global_factor, global_dte=global_dte)
        
        # Update metric cards with actual P&L values
        if acc1_strategy and acc2_strategy:
            try:
                total_pnl = acc1_pnl + acc2_pnl
            except:
                total_pnl = 0
            
            # Victory Milestone Check - Combined P&L from both accounts >= ₹10,000
            if total_pnl >= 10000 and not st.session_state.victory_milestone_reached:
                st.session_state.victory_milestone_reached = True
                st.session_state.victory_milestone_pnl = total_pnl
                st.session_state.victory_milestone_time = time.time()
            
            # Display victory overlay if milestone is reached
            if st.session_state.victory_milestone_reached:
                elapsed_time = time.time() - st.session_state.victory_milestone_time
                if elapsed_time < 3:
                    display_victory_overlay(st.session_state.victory_milestone_pnl)
                else:
                    st.session_state.victory_milestone_reached = False
            
            pnl_class = 'pnl-positive' if total_pnl >= 0 else 'pnl-negative'
            pnl_sign = "+" if total_pnl >= 0 else ""
            
            with metric_col3_placeholder:
                st.markdown(f"""
                <div class="metric-card">
                    <div class="metric-label">Total P&L (Both Accounts)</div>
                    <div class="metric-value {pnl_class}">{pnl_sign}₹{total_pnl:,.0f}</div>
                    <div class="metric-subtext">Combined Position</div>
                </div>
                """, unsafe_allow_html=True)
            
            with metric_col4_placeholder:
                account_count = len(valid_accounts)
                total_positions = len(acc1_positions) + len(acc2_positions)
                st.markdown(f"""
                <div class="metric-card">
                    <div class="metric-label">Account Summary</div>
                    <div class="metric-value">{account_count}</div>
                    <div class="metric-subtext">{total_positions} Total Positions</div>
                </div>
                """, unsafe_allow_html=True)
        
        if acc1_strategy and acc2_strategy:
            # Create main 2-column layout for both accounts
            col1, col2 = st.columns(2)
            
            # ACCOUNT 1 - Chart and Table Side by Side
            with col1:
                
                # Chart and Table Side by Side within Account 1
                acc1_chart_col, acc1_table_col = st.columns([1.2, 1])
                
                with acc1_chart_col:
                    acc1_payoff_chart = generate_payoff_chart(acc1_strategy, global_future_price, factor=1.0, title=f"{acc1_display_name}")
                    if acc1_payoff_chart:
                        st.plotly_chart(acc1_payoff_chart, use_container_width=True, height=420, key="acc1_chart")
                
                with acc1_table_col:
                    pnl_data = create_pnl_table_data(acc1_strategy)
                    pnl_df = pd.DataFrame(pnl_data)
                    
                    html_table = '<div class="table-container"><table class="pnl-table-styled">'
                    html_table += '<thead><tr><th>Price</th><th>Combined P&L</th></tr></thead>'
                    html_table += '<tbody>'
                    
                    for _, row in pnl_df.iterrows():
                        price = row['Price']
                        pnl = row['P&L']
                        pnl_class = 'pnl-positive' if pnl >= 0 else 'pnl-negative'
                        pnl_formatted = f"{pnl:+,}"
                        html_table += f'<tr><td>{price:,}</td><td class="{pnl_class}">{pnl_formatted}</td></tr>'
                    
                    html_table += '</tbody></table></div>'
                    st.markdown(html_table, unsafe_allow_html=True)
            
            # ACCOUNT 2 - Chart and Table Side by Side
            with col2:
                
                # Chart and Table Side by Side within Account 2
                acc2_chart_col, acc2_table_col = st.columns([1.2, 1])
                
                with acc2_chart_col:
                    acc2_payoff_chart = generate_payoff_chart(acc2_strategy, global_future_price, factor=1.0, title=f"{acc2_display_name}")
                    if acc2_payoff_chart:
                        st.plotly_chart(acc2_payoff_chart, use_container_width=True, height=420, key="acc2_chart")
                
                with acc2_table_col:
                    pnl_data = create_pnl_table_data(acc2_strategy)
                    pnl_df = pd.DataFrame(pnl_data)
                    
                    html_table = '<div class="table-container"><table class="pnl-table-styled">'
                    html_table += '<thead><tr><th>Price</th><th>Combined P&L</th></tr></thead>'
                    html_table += '<tbody>'
                    
                    for _, row in pnl_df.iterrows():
                        price = row['Price']
                        pnl = row['P&L']
                        pnl_class = 'pnl-positive' if pnl >= 0 else 'pnl-negative'
                        pnl_formatted = f"{pnl:+,}"
                        html_table += f'<tr><td>{price:,}</td><td class="{pnl_class}">{pnl_formatted}</td></tr>'
                    
                    html_table += '</tbody></table></div>'
                    st.markdown(html_table, unsafe_allow_html=True)

        # Add styling for market depth section
        st.markdown("""
        <style>
        .market-depth-container {
            border: 1px solid #D4A574;
            border-radius: 8px;
            padding: 20px;
            background-color: #000000;
            margin: 15px 0;
        }
        
        .strike-section-title {
            color: #D4A574;
            font-size: 20px;
            font-weight: bold;
            text-align: center;
            margin: 0 0 20px 0;
            padding-bottom: 12px;
        }
        
        .strike-info {
            color: #ffffff;
            font-size: 14px;
            text-align: center;
            margin: 0;
        }
        
        .strike-title {
            color: #D4A574;
            font-size: 16px;
            font-weight: bold;
            margin-bottom: 6px;
        }
        
        .strike-ltp-vol {
            color: #D4A574;
            font-size: 13px;
            margin-bottom: 12px;
        }
        
        .depth-table-container {
            margin: 0;
            border: 1px solid #D4A574;
            border-radius: 0;
            overflow: hidden;
        }
        
        .depth-table {
            width: 100%;
            border-collapse: collapse;
            background-color: #000000;
            border: none;
        }
        
        .depth-table thead {
            background-color: #000000;
        }
        
        .depth-table th {
            background-color: #000000;
            color: #D4A574;
            border: 1px solid #D4A574;
            padding: 10px 6px;
            text-align: center;
            font-weight: bold;
            font-size: 12px;
        }
        
        .depth-table td {
            border: 1px solid #D4A574;
            padding: 8px 6px;
            text-align: center;
            background-color: #000000;
            color: #ffffff;
            font-size: 12px;
        }
        
        .depth-table tbody tr:hover td {
            background-color: #1a1a1a;
        }
        
        .bid-price {
            color: #00ff00;
            font-weight: bold;
        }
        
        .ask-price {
            color: #ff6b6b;
            font-weight: bold;
        }
        
        .strike-grid {
            display: grid;
            grid-template-columns: 1fr 1fr;
            gap: 20px;
        }
        </style>
        """, unsafe_allow_html=True)
        
        # Fetch market depth for both accounts
        acc1_positions = valid_accounts[0].get("positions", [])
        acc2_positions = valid_accounts[1].get("positions", [])
        
        acc1_api_key = valid_accounts[0].get("api_key", "")
        acc1_access_token = valid_accounts[0].get("access_token", "")
        acc2_api_key = valid_accounts[1].get("api_key", "")
        acc2_access_token = valid_accounts[1].get("access_token", "")
        
        # Extract CE and PE symbols from positions
        if acc1_positions:
            acc1_ce = [p for p in acc1_positions if 'CE' in p.get('tradingsymbol', '')][0] if any('CE' in p.get('tradingsymbol', '') for p in acc1_positions) else None
            acc1_pe = [p for p in acc1_positions if 'PE' in p.get('tradingsymbol', '')][0] if any('PE' in p.get('tradingsymbol', '') for p in acc1_positions) else None
        else:
            acc1_ce = acc1_pe = None
        
        if acc2_positions:
            acc2_ce = [p for p in acc2_positions if 'CE' in p.get('tradingsymbol', '')][0] if any('CE' in p.get('tradingsymbol', '') for p in acc2_positions) else None
            acc2_pe = [p for p in acc2_positions if 'PE' in p.get('tradingsymbol', '')][0] if any('PE' in p.get('tradingsymbol', '') for p in acc2_positions) else None
        else:
            acc2_ce = acc2_pe = None
        
        # Display unified market depth for both accounts (side by side)
        if acc1_ce and acc1_pe and acc2_ce and acc2_pe:
            # Fetch market depth data from Account 1 (since both accounts have same data)
            ce_exchange = acc1_ce.get('exchange', 'MCX')
            ce_symbol = acc1_ce.get('tradingsymbol', '')
            ce_symbol_full = f"{ce_exchange}:{ce_symbol}"
            ce_strike = int(re.search(r'(\d+)CE', ce_symbol).group(1))
            
            pe_exchange = acc1_pe.get('exchange', 'MCX')
            pe_symbol = acc1_pe.get('tradingsymbol', '')
            pe_symbol_full = f"{pe_exchange}:{pe_symbol}"
            pe_strike = int(re.search(r'(\d+)PE', pe_symbol).group(1))
            
            ce_depth = fetch_market_depth(acc1_api_key, acc1_access_token, ce_symbol_full)
            pe_depth = fetch_market_depth(acc1_api_key, acc1_access_token, pe_symbol_full)
            
            if ce_depth and pe_depth:
                # Build CE table
                ce_html = '<table style="width:100%;border-collapse:collapse;background:#000;border:2px solid #D4A574;font-size:11px;"><tr style="background:#000"><th style="color:#D4A574;border:1px #D4A574 solid;padding:4px 3px">QTY</th><th style="color:#D4A574;border:1px #D4A574 solid;padding:4px 3px">BID</th><th style="color:#D4A574;border:1px #D4A574 solid;padding:4px 3px">ASK</th><th style="color:#D4A574;border:1px #D4A574 solid;padding:4px 3px">QTY</th></tr>'
                
                bids = ce_depth.get('bids', [])[:5]
                asks = ce_depth.get('asks', [])[:5]
                
                for i in range(max(len(bids), len(asks))):
                    bid_row = bids[i] if i < len(bids) else {'quantity': 0, 'price': 0}
                    ask_row = asks[i] if i < len(asks) else {'quantity': 0, 'price': 0}
                    ce_html += f'<tr style="background:#000"><td style="border:1px #D4A574 solid;padding:3px;text-align:center;color:#fff">{bid_row.get("quantity", 0)}</td><td style="border:1px #D4A574 solid;padding:3px;text-align:center;color:#00ff00;font-weight:bold">{bid_row.get("price", 0):,.0f}</td><td style="border:1px #D4A574 solid;padding:3px;text-align:center;color:#ff6b6b;font-weight:bold">{ask_row.get("price", 0):,.0f}</td><td style="border:1px #D4A574 solid;padding:3px;text-align:center;color:#fff">{ask_row.get("quantity", 0)}</td></tr>'
                
                ce_html += '</table>'
                
                # Build PE table
                pe_html = '<table style="width:100%;border-collapse:collapse;background:#000;border:2px solid #D4A574;font-size:11px;"><tr style="background:#000"><th style="color:#D4A574;border:1px #D4A574 solid;padding:4px 3px">QTY</th><th style="color:#D4A574;border:1px #D4A574 solid;padding:4px 3px">BID</th><th style="color:#D4A574;border:1px #D4A574 solid;padding:4px 3px">ASK</th><th style="color:#D4A574;border:1px #D4A574 solid;padding:4px 3px">QTY</th></tr>'
                
                bids = pe_depth.get('bids', [])[:5]
                asks = pe_depth.get('asks', [])[:5]
                
                for i in range(max(len(bids), len(asks))):
                    bid_row = bids[i] if i < len(bids) else {'quantity': 0, 'price': 0}
                    ask_row = asks[i] if i < len(asks) else {'quantity': 0, 'price': 0}
                    pe_html += f'<tr style="background:#000"><td style="border:1px #D4A574 solid;padding:3px;text-align:center;color:#fff">{bid_row.get("quantity", 0)}</td><td style="border:1px #D4A574 solid;padding:3px;text-align:center;color:#00ff00;font-weight:bold">{bid_row.get("price", 0):,.0f}</td><td style="border:1px #D4A574 solid;padding:3px;text-align:center;color:#ff6b6b;font-weight:bold">{ask_row.get("price", 0):,.0f}</td><td style="border:1px #D4A574 solid;padding:3px;text-align:center;color:#fff">{ask_row.get("quantity", 0)}</td></tr>'
                
                pe_html += '</table>'
                
                # Render combined HTML with proper styling
                depth_html = f"""
                <div style="border:1px solid #D4A574;border-radius:8px;padding:15px;background:#000;margin:10px 0">
                    <div style="color:#D4A574;text-align:center;font-size:16px;font-weight:bold;margin-bottom:15px;padding-bottom:10px">📊 Shorted Strike Depth</div>
                    <div style="display:grid;grid-template-columns:1fr 1fr;gap:15px">
                        <div>
                            <div style="text-align:center;margin-bottom:10px">
                                <div style="color:#D4A574;font-size:14px;font-weight:bold">{ce_strike:,} CE</div>
                                <div style="color:#D4A574;font-size:20px">LTP {ce_depth['ltp']:,.0f}  || <span style="color:#0099ff !important">Vol {ce_depth['volume']:,.0f}</span></div>
                            </div>
                            {ce_html}
                        </div>
                        <div>
                            <div style="text-align:center;margin-bottom:10px">
                                <div style="color:#D4A574;font-size:14px;font-weight:bold">{pe_strike:,} PE</div>
                                <div style="color:#D4A574;font-size:20px">LTP {pe_depth['ltp']:,.0f}  ||  <span style="color:#0099ff !important">Vol {pe_depth['volume']:,.0f}</span></div>
                            </div>
                            {pe_html}
                        </div>
                    </div>
                </div>
                """
                
                st.markdown(depth_html, unsafe_allow_html=True)
         
        silver_data = valid_accounts[0].get("silver_data", {})
        option_base = silver_data.get("option_base", "")
        expiry_date = silver_data.get("expiry_date", "")
        
        atm_strike = get_atm_strike(global_future_price)
        strikes = generate_atm_strikes(atm_strike, num_strikes=3)
        
        # Fetch option chain data from first account
        first_account = valid_accounts[0]
        option_data = {}
        if option_base and first_account.get("api_key") and first_account.get("access_token"):
            option_data = fetch_option_chain_data(
                first_account.get("api_key"), 
                first_account.get("access_token"), 
                strikes, 
                option_base,
                future_price=global_future_price,  # Pass current future price for IV calculation
                expiry_date=expiry_date  # Pass expiry date for IV calculation
            )
        
        # Create ATM summary data with real prices
        atm_data = []
        for strike in strikes:
            is_atm = strike == atm_strike
            strike_data = option_data.get(strike, {
                'ce_price': 0,
                'pe_price': 0,
                'combined': 0,
                'combined_pct': 0,
                'ce_iv': 0,
                'pe_iv': 0
            })
            
            atm_data.append({
                "Strike": f"({int(strike)})" if is_atm else int(strike),
                "Strike_Val": strike,
                "CE": strike_data.get('ce_price', 0),
                "CE IV": f"{strike_data.get('ce_iv', 0):.2f}%",
                "PE": strike_data.get('pe_price', 0),
                "PE IV": f"{strike_data.get('pe_iv', 0):.2f}%",
                "Combined": strike_data.get('combined', 0),
                "Combined_Pct": strike_data.get('combined_pct', 0),
                "Is_ATM": is_atm
            })
        
        # Display ATM table with color coding
        atm_df = pd.DataFrame(atm_data)
        
        # Custom CSS for ATM table styling - matching Image 2
        st.markdown("""
        <style>
        .atm-container {
            border: 1px solid #D4A574;
            border-radius: 8px;
            padding: 15px;
            background-color: #000000;
            margin: 10px 0;
        }
        .atm-title {
            text-align: center;
            color: #D4A574;
            font-size: 18px;
            font-weight: bold;
            margin-bottom: 15px;
            padding-bottom: 12px;
        }
        .atm-table {
            width: 100%;
            border-collapse: collapse;
            background-color: #000000;
            border: 1px solid #D4A574;
        }
        .atm-table td, .atm-table th {
            border: 1px solid #D4A574;
            padding: 6px 4px;
            text-align: center;
            font-size: 12px;
            height: 25px;
        }
        .atm-header {
            background-color: #000000;
            color: #D4A574;
            font-weight: bold;
            font-size: 13px;
            border: 1px solid #D4A574;
        }
        .strike-cell {
            color: #D4A574;
            font-weight: bold;
            border: 1px solid #D4A574 !important;
            padding: 6px 4px !important;
            background-color: #000000;
            text-align: center;
            height: 25px;
        }
        .strike-cell-atm {
            color: #D4A574;
            font-weight: bold;
            border: 1px solid #D4A574 !important;
            padding: 6px 4px !important;
            background-color: #1a1a1a;
            text-align: center;
            height: 25px;
        }
        .ce-cell {
            color: #00ff00;
            font-weight: bold;
            height: 25px;
        }
        .ce-iv-cell {
            color: #00ff00;
            font-weight: bold;
            height: 25px;
        }
        .pe-cell {
            color: #ff6b6b;
            font-weight: bold;
            height: 25px;
        }
        .pe-iv-cell {
            color: #ff6b6b;
            font-weight: bold;
            height: 25px;
        }
        .combined-cell {
            color: #00ff00;
            font-weight: bold;
            border: 1px solid #D4A574 !important;
            padding: 6px 4px !important;
            background-color: #000000;
            line-height: 1.4;
            height: 25px;
        }
        .combined-value {
            font-size: 12px;
            color: #00ff00;
            font-weight: bold;
            display: block;
        }
        .combined-pct {
            font-size: 9px;
            color: #00ff00;
            display: block;
            margin-top: 2px;
        }
        </style>
        """, unsafe_allow_html=True)
        
        # Build HTML table matching Image 2
        table_html = "<div class='atm-container'>"
        table_html += "<div class='atm-title'>ATM Summary</div>"
        table_html += "<table class='atm-table'>"
        
        # Header row
        table_html += "<tr>"
        headers = ["Strike", "CE", "CE IV", "PE", "PE IV", "Combined"]
        for header in headers:
            table_html += f"<th class='atm-header'>{header}</th>"
        table_html += "</tr>"
        
        # Data rows
        for idx, row in atm_df.iterrows():
            table_html += "<tr>"
            
            # Strike column - GOLD color with border, highlight ATM
            is_atm = row['Is_ATM']
            strike_class = "strike-cell-atm" if is_atm else "strike-cell"
            table_html += f"<td class='{strike_class}'>{row['Strike']}</td>"
            
            # CE price - Green
            ce_price = row['CE']
            table_html += f"<td class='ce-cell'>{ce_price:,.0f}</td>"
            
            # CE IV - Green
            table_html += f"<td class='ce-iv-cell'>{row['CE IV']}</td>"
            
            # PE price - Red
            pe_price = row['PE']
            table_html += f"<td class='pe-cell'>{pe_price:,.0f}</td>"
            
            # PE IV - Red
            table_html += f"<td class='pe-iv-cell'>{row['PE IV']}</td>"
            
            # Combined - Green with gold box border and percentage
            combined = row['Combined']
            combined_pct = row['Combined_Pct']
            table_html += f"<td class='combined-cell'><span class='combined-value'>{combined:,.0f}</span><span class='combined-pct'>{combined_pct:.2f}%</span></td>"
            
            table_html += "</tr>"
        
        table_html += "</table>"
        table_html += "</div>"
        st.markdown(table_html, unsafe_allow_html=True)

# ==================== LOGIN ====================
elif page == "Login":
    st.header("🔐 Login to Kite Connect (Multi-Account)")
    
    # Select account to login
    account_names = [acc.get("name", f"Account {i+1}") for i, acc in enumerate(accounts)]
    selected_account_idx = st.selectbox("Select Account to Login:", range(len(accounts)), format_func=lambda i: account_names[i])
    selected_account = accounts[selected_account_idx]
    
    # Display current login status for this account
    if selected_account.get("access_token"):
        st.success(f"✅ {selected_account.get('name', 'Account')} is already logged in!")
        if st.button(f"Logout from {selected_account.get('name', 'Account')}"):
            selected_account["access_token"] = ""
            st.session_state.config = config
            save_config(config)
            st.rerun()
    else:
        st.info(f"Please enter your request token to login to {selected_account.get('name', 'Account')}")
        
        request_token = st.text_input("Enter Request Token:", type="password", key=f"request_token_{selected_account_idx}")
        
        if st.button("Generate Session", type="primary", key=f"login_btn_{selected_account_idx}"):
            try:
                api_key = selected_account.get("api_key", "")
                secret_key = selected_account.get("secret_key", "")
                
                if not api_key or not secret_key:
                    st.error("❌ API Key and Secret Key not found for this account. Please configure them first in Config Manager.")
                else:
                    with st.spinner("🔄 Logging in and fetching account details..."):
                        kite = KiteConnect(api_key=api_key)
                        session_data = kite.generate_session(request_token, secret_key)
                        
                        # Save access token to the selected account
                        selected_account["access_token"] = session_data["access_token"]
                        kite.set_access_token(session_data["access_token"])
                        
                        # Fetch profile data
                        profile_data = kite.profile()
                        
                        # Update account profile data
                        if "profile" not in selected_account:
                            selected_account["profile"] = {}
                        selected_account["profile"]["name"] = profile_data.get("user_name", "Trader")
                        selected_account["profile"]["email"] = profile_data.get("email", "")
                        selected_account["profile"]["current_fund_value"] = profile_data.get("equity", {}).get("net_worth", 0)
                        
                        # Fetch positions
                        positions_data = kite.positions()
                        net_positions = positions_data.get("net", []) if positions_data else []
                        
                        # Format and save positions
                        formatted_positions = []
                        for pos in net_positions:
                            formatted_positions.append({
                                "tradingsymbol": pos.get("tradingsymbol", ""),
                                "exchange": pos.get("exchange", ""),
                                "instrument_token": pos.get("instrument_token", 0),
                                "quantity": pos.get("quantity", 0),
                                "buy_value": pos.get("buy_value", 0),
                                "sell_value": pos.get("sell_value", 0),
                                "average_price": pos.get("average_price", 0)
                            })
                        
                        selected_account["positions"] = formatted_positions
                        
                        st.session_state.config = config
                        save_config(config)
                        
                        st.success(f"✅ Login successful for {selected_account.get('name', 'Account')}!")
                        st.success(f"📍 Fetched {len(formatted_positions)} live positions")
                        
                        # Display fetched details
                        with st.expander("📊 Fetched Account Details"):
                            col1, col2 = st.columns(2)
                            with col1:
                                st.write("**Profile:**")
                                st.write(f"- Name: {selected_account['profile'].get('name', 'N/A')}")
                                st.write(f"- Email: {selected_account['profile'].get('email', 'N/A')}")
                            with col2:
                                st.write("**Account Info:**")
                                st.write(f"- Fund Value: ₹{selected_account['profile'].get('current_fund_value', 0):,.2f}")
                                st.write(f"- Positions: {len(formatted_positions)}")
                            
                            st.write("**Live Positions:**")
                            if formatted_positions:
                                pos_df = pd.DataFrame(formatted_positions)
                                st.dataframe(pos_df, use_container_width=True)
                            else:
                                st.info("No open positions found")
                        
                        st.rerun()
            except Exception as e:
                st.error(f"❌ Login failed: {str(e)}")
        
        st.subheader("How to get Request Token:")
        st.write("""
        1. Click the login link below
        2. Log in with your Zerodha account
        3. Copy the request token from the redirect URL
        4. Paste it above and click "Generate Session"
        """)
        
        api_key = selected_account.get("api_key", "")
        if api_key:
            login_url = KiteConnect(api_key=api_key).login_url()
            st.markdown(f"[🔗 Click here to login]({login_url})")
        else:
            st.warning("⚠️ API Key not configured for this account. Please configure it in Config Manager.")
    
    st.subheader("Account List:")
    for i, acc in enumerate(accounts):
        status = "✅ Logged In" if acc.get("access_token") else "❌ Not Logged In"
        pos_count = len(acc.get("positions", []))
        st.write(f"- **{acc.get('name', f'Account {i+1}')}**: {status} | Positions: {pos_count}")

# ==================== CONFIG MANAGER ====================
elif page == "Config Manager":
    st.header("⚙️ Configuration Manager (Multi-Account)")
    
    # Select account to configure
    account_names = [acc.get("name", f"Account {i+1}") for i, acc in enumerate(accounts)]
    selected_account_idx = st.selectbox("Select Account to Configure:", range(len(accounts)), format_func=lambda i: account_names[i])
    selected_account = accounts[selected_account_idx]
    
    # Display account status
    col1, col2, col3 = st.columns(3)
    with col1:
        status = "✅ Logged In" if selected_account.get("access_token") else "❌ Not Logged In"
        st.metric("Login Status", status)
    with col2:
        pos_count = len(selected_account.get("positions", []))
        st.metric("Positions", pos_count)
    with col3:
        fund_value = selected_account.get("profile", {}).get("current_fund_value", 0)
        st.metric("Fund Value", f"₹{fund_value:,.2f}")
    
    # API Credentials
    st.subheader("🔑 API Credentials")
    new_api_key = st.text_input("API Key:", value=selected_account.get("api_key", ""), key=f"api_{selected_account_idx}")
    new_secret_key = st.text_input("Secret Key:", value=selected_account.get("secret_key", ""), type="password", key=f"secret_{selected_account_idx}")
    
    # Account Name
    st.subheader("📛 Account Name")
    new_account_name = st.text_input("Account Name:", value=selected_account.get("name", "Account"), key=f"name_{selected_account_idx}")
    
    
    # Profile Information
    st.subheader("👤 Profile Information")
    profile = selected_account.get("profile", {})
    profile_name = st.text_input("Profile Name:", value=profile.get("name", ""), key=f"prof_name_{selected_account_idx}")
    profile_email = st.text_input("Email:", value=profile.get("email", ""), key=f"email_{selected_account_idx}")
    profile_fund = st.number_input("Current Fund Value:", value=float(profile.get("current_fund_value", 0.0)), step=0.01, key=f"fund_{selected_account_idx}")
    
    # Silver Data Configuration
    st.subheader("🔗 Silver Data Configuration")
    
    silver_data = selected_account.get("silver_data", {})
    current_future_input = st.text_input(
        "Current Future Symbol (e.g., MCX:SILVERM26JUNFUT):", 
        value=silver_data.get("current_future", ""),
        key=f"future_{selected_account_idx}"
    )
    
    option_base_input = st.text_input(
        "Option Base (e.g., 26MAY for MCX:SILVER26MAY98000CE):",
        value=silver_data.get("option_base", ""),
        help="Format: YYMMM (e.g., 26MAY, 26JUN). This is used to build option symbols for CE/PE fetching.",
        key=f"opt_base_{selected_account_idx}"
    )
    
    expiry_date_input = st.date_input(
        "Expiry Date:",
        value=datetime.strptime(silver_data.get("expiry_date", "2026-05-28"), "%Y-%m-%d").date() if silver_data.get("expiry_date") else datetime.now().date(),
        key=f"expiry_{selected_account_idx}"
    )
    
    st.info("💡 **Note:** Enter the Option Base (YY+MMM) from the option symbol. The system will fetch CE/PE options using MCX exchange format.")
    
    # Fetch Live Positions Button
    st.subheader("📊 Live Positions")
    if selected_account.get("access_token"):
        if st.button("🔄 Fetch Live Positions Now", type="primary", key=f"fetch_pos_{selected_account_idx}"):
            try:
                with st.spinner("Fetching live positions..."):
                    kite = KiteConnect(api_key=selected_account.get("api_key"))
                    kite.set_access_token(selected_account.get("access_token"))
                    
                    # Fetch positions
                    positions_data = kite.positions()
                    net_positions = positions_data.get("net", []) if positions_data else []
                    
                    # Format positions
                    formatted_positions = []
                    for pos in net_positions:
                        formatted_positions.append({
                            "tradingsymbol": pos.get("tradingsymbol", ""),
                            "exchange": pos.get("exchange", ""),
                            "instrument_token": pos.get("instrument_token", 0),
                            "quantity": pos.get("quantity", 0),
                            "buy_value": pos.get("buy_value", 0),
                            "sell_value": pos.get("sell_value", 0),
                            "average_price": pos.get("average_price", 0)
                        })
                    
                    selected_account["positions"] = formatted_positions
                    st.session_state.config = config
                    save_config(config)
                    
                    st.success(f"✅ Fetched {len(formatted_positions)} live positions!")
            except Exception as e:
                st.error(f"❌ Error fetching positions: {str(e)}")
    else:
        st.warning("⚠️ Please login to this account first to fetch live positions")
    
    # Display current positions
    if selected_account.get("positions"):
        st.subheader("Current Positions:")
        pos_df = pd.DataFrame(selected_account["positions"])
        st.dataframe(pos_df, use_container_width=True)
    else:
        st.info("No positions found for this account")
    

# ==================== DEPLOY PAGE ====================
elif page == "Deploy":
    st.title("🚀 Deploy & Launch")
    
    st.markdown("""
    <style>
    .deploy-section {
        background: linear-gradient(135deg, #1a1a1a 0%, #2d2d2d 100%);
        border: 1px solid #D4A574;
        border-radius: 12px;
        padding: 25px;
        margin: 20px 0;
    }
    .deploy-title {
        color: #D4A574;
        font-size: 24px;
        font-weight: bold;
        margin-bottom: 15px;
    }
    .deploy-status {
        color: #00ff00;
        font-size: 18px;
        font-weight: bold;
    }
    .deploy-info {
        color: #cccccc;
        font-size: 14px;
        line-height: 1.6;
        margin: 10px 0;
    }
    </style>
    """, unsafe_allow_html=True)
    
    col1, col2 = st.columns([1, 1], gap="large")
    
    with col1:
        st.markdown('<div class="deploy-section"><div class="deploy-title">📊 Application Status</div>', unsafe_allow_html=True)
        st.markdown('<div class="deploy-status">✓ Active & Running</div>', unsafe_allow_html=True)
        st.markdown('<div class="deploy-info">Version: 2.0<br>Status: Production Ready<br>Last Updated: 2026-04-28</div>', unsafe_allow_html=True)
        st.markdown('</div>', unsafe_allow_html=True)
    
    with col2:
        st.markdown('<div class="deploy-section"><div class="deploy-title">🔧 Configuration Status</div>', unsafe_allow_html=True)
        if config.get("accounts") and any(acc.get("access_token") for acc in config["accounts"]):
            st.markdown('<div class="deploy-status">✓ Configured</div>', unsafe_allow_html=True)
            st.markdown(f'<div class="deploy-info">Active Accounts: {len([a for a in config["accounts"] if a.get("access_token")])}</div>', unsafe_allow_html=True)
        else:
            st.markdown('<div class="deploy-status">⚠ Pending Configuration</div>', unsafe_allow_html=True)
            st.markdown('<div class="deploy-info">Please configure accounts in Config Manager</div>', unsafe_allow_html=True)
        st.markdown('</div>', unsafe_allow_html=True)
    
    st.markdown('<div class="deploy-section"><div class="deploy-title">📋 Deployment Checklist</div>', unsafe_allow_html=True)
    
    checklist_items = [
        ("✓", "Application initialized and running"),
        ("✓", "Dark theme with golden accent colors applied"),
        ("✓", "Navigation buttons optimized and organized"),
        ("✓", "Responsive design for all screen sizes"),
        ("✓", "Sound alerts configured"),
    ]
    
    for icon, item in checklist_items:
        st.markdown(f'<div class="deploy-info">{icon} {item}</div>', unsafe_allow_html=True)
    
    st.markdown('</div>', unsafe_allow_html=True)
    
    
    st.info("✅ **Application is deployed and ready for trading!** Navigate to Dashboard to start monitoring your positions.")

    # Save and Reset buttons
    col1, col2 = st.columns(2)
    
    with col1:
        if st.button("💾 Save Configuration", type="primary", key=f"save_{selected_account_idx}"):
            # Update account
            selected_account["name"] = new_account_name
            selected_account["api_key"] = new_api_key
            selected_account["secret_key"] = new_secret_key
            selected_account["profile"] = {
                "name": profile_name,
                "email": profile_email,
                "current_fund_value": profile_fund
            }
            selected_account["silver_data"] = {
                "current_future": current_future_input,
                "option_base": option_base_input,
                "expiry_date": expiry_date_input.strftime("%Y-%m-%d")
            }
            
            st.session_state.config = config
            save_config(config)
            st.success("✅ Configuration saved successfully!")
    
    with col2:
        if st.button("🔄 Reset to Defaults", key=f"reset_{selected_account_idx}"):
            st.session_state.config = load_config()
            st.rerun()
    
    st.divider()
    
    # Account overview
    st.subheader("📊 Account Overview:")
    for i, acc in enumerate(accounts):
        status = "✅" if acc.get("access_token") else "❌"
        pos_count = len(acc.get("positions", []))
        col1, col2, col3 = st.columns([3, 1, 1])
        with col1:
            st.write(f"{status} **{acc.get('name', f'Account {i+1}')}** - API Key: {acc.get('api_key', 'N/A')[:8]}...")
        with col2:
            st.write(f"Positions: {pos_count}")
        with col3:
            if acc.get("access_token"):
                st.write("✅ Logged In")
            else:
                st.write("❌ Not Logged In")
    
    
    # View raw config
    with st.expander("📄 View Raw Config (JSON)"):
        st.json(config)
