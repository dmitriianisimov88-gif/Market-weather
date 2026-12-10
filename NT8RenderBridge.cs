using System;
using System.Globalization;
using System.Text;
using System.Net.Http;
using System.Threading.Tasks;
using NinjaTrader.Data;
using NinjaTrader.NinjaScript;

namespace NinjaTrader.NinjaScript.Indicators
{
    public class ESMarketWeatherBridge : Indicator
    {
        private const string ApiKey = "PASTE_RENDER_KEY_HERE";
        private static readonly HttpClient client = new HttpClient { Timeout = TimeSpan.FromSeconds(5) };
        private volatile bool warmed;
        private volatile bool busy;
        protected override void OnStateChange()
        {
            if (State == State.SetDefaults)
            {
                Name = "ESMarketWeatherBridge";
                Description = "Render ES candle bridge";
                Calculate = Calculate.OnEachTick;
                IsOverlay = true;
                IsSuspendedWhileInactive = false;
            }
        }
        protected override void OnBarUpdate()
        {
            if (State != State.Realtime || CurrentBar < 1 || BarsInProgress != 0)
                return;
            if (BarsPeriod.BarsPeriodType != BarsPeriodType.Minute || BarsPeriod.Value != 1)
                return;
            if (!warmed || IsFirstTickOfBar)
            {
                if (busy) return;
                int count = Math.Min(CurrentBar, warmed ? 3 : 500);
                var s = new StringBuilder();
                s.Append("{\"instrument\":\"").Append(Instrument.FullName).Append("\",\"bars\":[");
                for (int i = count; i >= 1; i--)
                {
                    if (i != count) s.Append(",");
                    // NT8 minute bars are end-stamped. Configure NT8 time zone to Windows local time.
                    long t = new DateTimeOffset(Time[i]).ToUnixTimeSeconds() - 60;
                    s.AppendFormat(CultureInfo.InvariantCulture, "[{0},{1},{2},{3},{4},{5}]", t, Open[i], High[i], Low[i], Close[i], Volume[i]);
                }
                s.Append("]}");
                busy = true;
                Send(s.ToString());
            }
        }
        private async void Send(string payload)
        {
            try
            {
                using (var body = new StringContent(payload, Encoding.UTF8, "application/json"))
                using (var req = new HttpRequestMessage(HttpMethod.Post, "https://market-weather-dznt.onrender.com/api/nt8/ingest"))
                {
                    req.Headers.Authorization = new System.Net.Http.Headers.AuthenticationHeaderValue("Bearer", ApiKey);
                    req.Content = body;
                    using (var response = await client.SendAsync(req))
                {
                    warmed = response.IsSuccessStatusCode;
                    Print("Render bridge: " + response.StatusCode);
                    }
                }
            }
            catch (Exception ex) { warmed = false; Print("Local bridge: " + ex.Message); }
            finally { busy = false; }
        }
    }
}
