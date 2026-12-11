# Vaisala

Chimera plugin for Vaisala WXT weather transmitters

This is a plugin for the [Chimera observatory control system](https://github.com/astroufsc/chimera).

## Installation

```bash
pip install -U chimera_vaisala
```

Or install from source:

```bash
pip install -U git+https://github.com/astroufsc/chimera-vaisala.git
```

## Configuration Example

Add the following to your `chimera.config` file:


```yaml
instruments:
    - name: vaisala
      type: Vaisala
      device: /dev/ttyUSB0
      id_station: 0
```

## Messages

The driver reads the ASCII automatic messages R1 (wind), R2 (temperature,
humidity, pressure) and R3 (precipitation). It does not read the composite R0
message. It also polls R3 every 10 seconds, because in the precipitation on/off
autosend mode (`M=R`) the transmitter sends nothing while it is dry.

- A value that has not arrived yet, or that the transmitter flags as invalid
  (`#` unit), reads as NaN.
- `rain_rate()` is the rain intensity `Ri` in mm/h. `is_raining()` is true when
  `Ri` or the hail intensity `Hi` is above zero. It raises if no R3 reading has
  arrived in the last 60 s, so that missing data is never read as dry.

## Tested Hardware

- Vaisala weather transmitter WXT520




## Development

### Setup Development Environment

```bash
# Clone the repository
git clone https://github.com/astroufsc/chimera-vaisala.git
cd chimera-vaisala

# Install dependencies
uv sync

# Install pre-commit hooks
uv run pre-commit install --install-hooks
```

### Running Tests

```bash
uv run pytest
```

### Code Quality

This project uses:
- [Ruff](https://docs.astral.sh/ruff/) for linting and formatting
- [pre-commit](https://pre-commit.com/) for automated checks

```bash
# Run linter
uv run ruff check

# Run formatter
uv run ruff format

# Run all pre-commit hooks
uv run pre-commit run --all-files
```

## License

GPL-2.0-or-later

## Contact

For more information, contact us on chimera's discussion list:
https://groups.google.com/forum/#!forum/chimera-discuss

Bug reports and patches are welcome and can be sent over our GitHub page:
https://github.com/astroufsc/chimera-vaisala
