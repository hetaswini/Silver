# Silver Trading App 🥈

A professional Streamlit-based trading dashboard for silver futures and options analysis using the KiteConnect API.

## Features

- **Multi-Account Support**: Manage multiple trading accounts
- **Real-time Dashboard**: Monitor live positions and P&L
- **Options Analysis**: Analyze options payoff diagrams
- **Strike Shift Monitoring**: Automatic CE/PE shift tracking
- **Sound Alerts**: Audio notifications for breakeven breaches and milestones
- **Dark Theme**: Professional black and gold UI
- **Session Management**: Secure API credential handling

## Installation

1. Clone the repository:
```bash
git clone https://github.com/YOUR_USERNAME/silver-trading-app.git
cd silver-trading-app
```

2. Create a virtual environment:
```bash
python -m venv .venv
.venv\Scripts\activate  # On Windows
source .venv/bin/activate  # On Mac/Linux
```

3. Install dependencies:
```bash
pip install -r requirements.txt
```

## Configuration

1. Create a `config.json` file in the project root with your KiteConnect API credentials
2. Update `KT_strategy.txt` with your trading strategy parameters

## Usage

Run the Streamlit app locally:
```bash
streamlit run silverApp.py
```

The app will open at `http://localhost:8501`

## Streamlit Community Cloud Deployment

1. Push your code to GitHub (see below)
2. Go to [share.streamlit.io](https://share.streamlit.io)
3. Click "New app"
4. Connect your GitHub repository
5. Select the branch and set main file as `silverApp.py`
6. Deploy!

## Project Structure

```
silver-trading-app/
├── silverApp.py           # Main Streamlit application
├── requirements.txt       # Python dependencies
├── config.json           # Configuration file (excluded from git)
├── KT_strategy.txt       # Strategy parameters
└── README.md             # This file
```

## Technologies

- **Streamlit**: Web app framework
- **KiteConnect**: Zerodha trading API
- **Plotly**: Interactive charts
- **Pandas**: Data analysis
- **Beautiful Soup**: Web scraping

## Notes

- Keep your API credentials secure - never commit `config.json` to Git
- Use `.gitignore` to exclude sensitive files
- For Streamlit Cloud, store API keys in Streamlit Secrets

## License

MIT License

## Support

For issues or questions, please open an issue on GitHub.
