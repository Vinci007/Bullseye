"""
Price Forecasting Service
Uses Facebook Prophet for short-term forecasts + a lightweight LSTM for
pattern recognition. Falls back gracefully if torch isn't available.
"""

import numpy as np
import pandas as pd
from dataclasses import dataclass
from typing import Optional
import warnings
warnings.filterwarnings('ignore')


@dataclass
class ForecastResult:
    period: str           # "1 Week" etc.
    target_price: float
    low_price: float
    high_price: float
    change_pct: float
    confidence: float     # 0–1
    direction: str        # UP | DOWN | SIDEWAYS
    model_used: str       # prophet | lstm | linear


class ForecastService:
    def __init__(self):
        self._prophet_available = self._check_prophet()
        self._torch_available   = self._check_torch()

    def _check_prophet(self) -> bool:
        try:
            from prophet import Prophet  # noqa
            return True
        except ImportError:
            return False

    def _check_torch(self) -> bool:
        try:
            import torch  # noqa
            return True
        except ImportError:
            return False

    # ── Main entry point ──────────────────────────────────────────────────────

    def forecast(self, symbol: str, candles: list[dict],
                 periods: list[int] = [7, 30, 90]) -> list[ForecastResult]:
        """
        Generate multi-period price forecasts.
        periods: list of calendar days ahead to forecast
        """
        df = self._prep(candles)
        if len(df) < 30:
            return self._linear_forecast(df, periods)

        results = []

        if self._prophet_available and len(df) >= 60:
            results = self._prophet_forecast(df, periods)
        else:
            results = self._linear_forecast(df, periods)

        # Overlay LSTM confidence if available
        if self._torch_available and len(df) >= 60:
            confidences = self._lstm_confidence(df, len(periods))
            for i, conf in enumerate(confidences):
                if i < len(results):
                    results[i].confidence = round(
                        results[i].confidence * 0.6 + conf * 0.4, 3
                    )

        return results

    # ── Prophet ───────────────────────────────────────────────────────────────

    def _prophet_forecast(self, df: pd.DataFrame,
                          periods: list[int]) -> list[ForecastResult]:
        from prophet import Prophet

        prophet_df = df[['date', 'Close']].rename(
            columns={'date': 'ds', 'Close': 'y'}
        )

        model = Prophet(
            daily_seasonality=False,
            weekly_seasonality=True,
            yearly_seasonality=True,
            changepoint_prior_scale=0.05,
            seasonality_prior_scale=10,
            interval_width=0.80,
        )
        model.add_seasonality(name='monthly', period=30.5, fourier_order=5)
        model.fit(prophet_df, show_progress=False)

        max_days = max(periods)
        future = model.make_future_dataframe(periods=max_days, freq='B')  # business days
        forecast = model.predict(future)

        current_price = float(df['Close'].iloc[-1])
        results = []
        labels = {7: '1 Week', 14: '2 Weeks', 30: '1 Month', 60: '2 Months', 90: '3 Months'}

        for days in periods:
            # Get forecast row closest to target date
            target_row = forecast.tail(days).iloc[-1]
            target_price = float(target_row['yhat'])
            low_price    = float(target_row['yhat_lower'])
            high_price   = float(target_row['yhat_upper'])
            change_pct   = (target_price - current_price) / current_price * 100

            # Confidence based on interval width vs price level
            interval_pct = (high_price - low_price) / target_price
            confidence = max(0.4, min(0.95, 1 - interval_pct * 2))
            # Decay confidence for longer horizons
            confidence *= (1 - days / 365 * 0.3)

            direction = 'UP' if change_pct > 1 else 'DOWN' if change_pct < -1 else 'SIDEWAYS'

            results.append(ForecastResult(
                period=labels.get(days, f'{days}D'),
                target_price=round(target_price, 2),
                low_price=round(low_price, 2),
                high_price=round(high_price, 2),
                change_pct=round(change_pct, 2),
                confidence=round(confidence, 3),
                direction=direction,
                model_used='prophet',
            ))

        return results

    # ── LSTM Confidence Estimator ──────────────────────────────────────────────

    def _lstm_confidence(self, df: pd.DataFrame,
                         n_periods: int) -> list[float]:
        """
        Lightweight LSTM that predicts directional confidence.
        Returns confidence scores (0–1) for each forecast period.
        """
        import torch
        import torch.nn as nn

        # Normalise close prices
        close = df['Close'].values.astype(np.float32)
        mn, mx = close.min(), close.max()
        norm = (close - mn) / (mx - mn + 1e-8)

        SEQ_LEN = 20

        # Build sequences
        X, y = [], []
        for i in range(len(norm) - SEQ_LEN - 1):
            X.append(norm[i:i+SEQ_LEN])
            y.append(1.0 if norm[i+SEQ_LEN] > norm[i+SEQ_LEN-1] else 0.0)

        if len(X) < 10:
            return [0.65] * n_periods

        X = torch.FloatTensor(X).unsqueeze(-1)  # (N, SEQ, 1)
        y = torch.FloatTensor(y)

        class MiniLSTM(nn.Module):
            def __init__(self):
                super().__init__()
                self.lstm = nn.LSTM(1, 32, batch_first=True, num_layers=1)
                self.fc   = nn.Sequential(nn.Linear(32, 16), nn.ReLU(), nn.Linear(16, 1), nn.Sigmoid())
            def forward(self, x):
                _, (h, _) = self.lstm(x)
                return self.fc(h[-1]).squeeze()

        model = MiniLSTM()
        opt = torch.optim.Adam(model.parameters(), lr=1e-3)
        loss_fn = nn.BCELoss()

        # Quick training — 30 epochs
        model.train()
        for _ in range(30):
            opt.zero_grad()
            pred = model(X)
            loss = loss_fn(pred, y)
            loss.backward()
            opt.step()

        # Predict on last sequence
        model.eval()
        with torch.no_grad():
            last_seq = torch.FloatTensor(norm[-SEQ_LEN:]).unsqueeze(0).unsqueeze(-1)
            base_conf = float(model(last_seq))

        # Decay confidence for longer horizons
        return [
            round(max(0.40, base_conf * (1 - i * 0.07)), 3)
            for i in range(n_periods)
        ]

    # ── Linear fallback ────────────────────────────────────────────────────────

    def _linear_forecast(self, df: pd.DataFrame,
                         periods: list[int]) -> list[ForecastResult]:
        from sklearn.linear_model import Ridge

        close = df['Close'].values
        n = len(close)
        X = np.arange(n).reshape(-1, 1)

        model = Ridge(alpha=1.0)
        model.fit(X, close)

        current_price = float(close[-1])
        std = float(np.std(close[-20:]))  # recent volatility
        results = []
        labels = {7: '1 Week', 14: '2 Weeks', 30: '1 Month', 60: '2 Months', 90: '3 Months'}

        for days in periods:
            target_price = float(model.predict([[n + days]])[0])
            change_pct   = (target_price - current_price) / current_price * 100
            # Widen band by horizon uncertainty
            band = std * np.sqrt(days / 5)
            confidence   = max(0.4, 0.72 - days / 365 * 0.25)
            direction    = 'UP' if change_pct > 1 else 'DOWN' if change_pct < -1 else 'SIDEWAYS'

            results.append(ForecastResult(
                period=labels.get(days, f'{days}D'),
                target_price=round(target_price, 2),
                low_price=round(target_price - band, 2),
                high_price=round(target_price + band, 2),
                change_pct=round(change_pct, 2),
                confidence=round(confidence, 3),
                direction=direction,
                model_used='linear',
            ))

        return results

    # ── Helpers ────────────────────────────────────────────────────────────────

    def _prep(self, candles: list[dict]) -> pd.DataFrame:
        df = pd.DataFrame(candles)
        df['date'] = pd.to_datetime(df['date'])
        df = df.sort_values('date').reset_index(drop=True)
        df = df.rename(columns={'open': 'Open', 'high': 'High',
                                 'low': 'Low', 'close': 'Close', 'volume': 'Volume'})
        df = df.dropna(subset=['Close'])
        return df
