# This is a helper script for creating network validation plots
import matplotlib.pyplot as plt
import pandas as pd

def plot_hourly_marginal_prices(
    n,
    buses=None,
    start=None,
    end=None,
    plot_spread=True,
):
    """
    Plot hourly marginal prices for selected buses and,
    optionally, the hourly price spread.

    Parameters
    ----------
    n : pypsa.Network
        Solved PyPSA network.

    buses : list of str, optional
        Buses to include. If None, automatically selects
        data-centre buses and excludes DSM buses.

    start : str or datetime, optional
        Start of plotting period.

    end : str or datetime, optional
        End of plotting period.

    plot_spread : bool
        If True, also plot the hourly difference between
        the maximum and minimum bus marginal prices.
    """

    # --------------------------------------------------
    # Select DC buses automatically
    # --------------------------------------------------
    if buses is None:
        buses = [
            c
            for c in n.buses_t.marginal_price.columns
            if "datacenter" in str(c).lower()
            and "dsm" not in str(c).lower()
        ]

    # --------------------------------------------------
    # Get prices
    # --------------------------------------------------
    prices = n.buses_t.marginal_price[buses].copy()

    if start is not None or end is not None:
        prices = prices.loc[start:end]

    # --------------------------------------------------
    # Plot hourly marginal prices
    # --------------------------------------------------
    plt.figure(figsize=(14, 6))

    for bus in buses:
        plt.plot(
            prices.index,
            prices[bus],
            label=bus,
        )

    plt.title(
        "Hourly Marginal Prices Across Data Centre Buses"
    )
    plt.xlabel("Time")
    plt.ylabel("Marginal Price (£/MWh)")

    plt.grid(
        True,
        alpha=0.3,
    )

    plt.legend(
        bbox_to_anchor=(1.02, 1),
        loc="upper left",
    )

    plt.tight_layout()
    plt.show()

    # --------------------------------------------------
    # Calculate and plot price spread
    # --------------------------------------------------
    if plot_spread:

        spread = (
            prices.max(axis=1)
            - prices.min(axis=1)
        )

        plt.figure(figsize=(14, 4))

        plt.plot(
            spread.index,
            spread,
            label="Max bus price - Min bus price",
        )

        plt.title(
            "Hourly Marginal Price Spread "
            "Across Selected DC Buses"
        )

        plt.xlabel("Time")
        plt.ylabel("Price Spread (£/MWh)")

        plt.grid(
            True,
            alpha=0.3,
        )

        plt.legend()
        plt.tight_layout()
        plt.show()

        # Print summary
        print("\nMarginal price spread statistics:")
        print(spread.describe())

    return prices

# Example run
# prices = plot_hourly_marginal_prices(
#     network,
#     buses=[
#         "datacenter_Scotland",
#         "datacenter_West Midlands",
#         "datacenter_North East",
#     ],
#     start="2030-01-01",
#     end="2030-01-31",
# )


def get_dc_parent_buses(
    n,
    dc_buses=None,
):
    """
    Find the parent grid bus connected to each data-centre bus.

    Excludes virtual spatial-shifting links and DSM links.

    Returns
    -------
    dict
        {data_center_bus: parent_grid_bus}
    """

    if dc_buses is None:
        dc_buses = [
            c
            for c in n.buses.index
            if "datacenter" in str(c).lower()
            and "dsm" not in str(c).lower()
        ]

    dc_to_parent = {}

    excluded_carriers = [
        "virtual_link",
        "dsm",
    ]

    for dc in dc_buses:

        connected_links = n.links[
            (
                n.links["bus0"].astype(str).eq(str(dc))
                |
                n.links["bus1"].astype(str).eq(str(dc))
            )
            &
            ~n.links["carrier"].isin(
                excluded_carriers
            )
        ]

        if connected_links.empty:
            print(
                f"Warning: no parent connection found for {dc}"
            )
            continue

        # Find the bus at the opposite end of the link
        parent_candidates = []

        for _, link in connected_links.iterrows():

            if str(link["bus0"]) == str(dc):
                parent = link["bus1"]

            else:
                parent = link["bus0"]

            # Do not accidentally select another DC/DSM bus
            if (
                "datacenter" not in str(parent).lower()
                and "dsm" not in str(parent).lower()
            ):
                parent_candidates.append(parent)

        parent_candidates = list(
            dict.fromkeys(parent_candidates)
        )

        if len(parent_candidates) == 1:
            dc_to_parent[dc] = parent_candidates[0]

        elif len(parent_candidates) > 1:
            print(
                f"Warning: multiple possible parents for {dc}: "
                f"{parent_candidates}"
            )

            # Use first candidate
            dc_to_parent[dc] = parent_candidates[0]

        else:
            print(
                f"Warning: no valid parent grid bus found for {dc}"
            )

    return dc_to_parent

# Example run
# dc_to_parent = get_dc_parent_buses(network)

# print("\nData centre -> parent grid bus")

# for dc, parent in dc_to_parent.items():
#     print(
#         f"{dc:30s} -> {parent}"
#     )

def plot_parent_bus_marginal_prices(
    n,
    dc_buses=None,
    start=None,
    end=None,
    plot_spread=True,
):
    """
    Plot hourly marginal prices of the parent grid buses
    connected to the selected data centres.
    """

    # --------------------------------------------------
    # Find parent buses
    # --------------------------------------------------

    dc_to_parent = get_dc_parent_buses(
        n,
        dc_buses=dc_buses,
    )

    if len(dc_to_parent) == 0:
        raise ValueError(
            "No parent buses were found."
        )

    # Remove duplicate parents if more than one DC
    # connects to the same grid bus
    parent_buses = list(
        dict.fromkeys(
            dc_to_parent.values()
        )
    )

    print("\nParent buses selected:")

    for bus in parent_buses:
        print(f"  {bus}")

    # --------------------------------------------------
    # Check marginal-price availability
    # --------------------------------------------------

    available_parent_buses = [
        bus
        for bus in parent_buses
        if bus in n.buses_t.marginal_price.columns
    ]

    missing = set(parent_buses) - set(
        available_parent_buses
    )

    if missing:
        print(
            "\nWarning: these parent buses have no "
            "marginal-price results:"
        )

        for bus in missing:
            print(f"  {bus}")

    if not available_parent_buses:
        raise ValueError(
            "None of the parent buses have marginal-price data."
        )

    # --------------------------------------------------
    # Get prices
    # --------------------------------------------------

    prices = (
        n.buses_t.marginal_price[
            available_parent_buses
        ]
        .copy()
    )

    if start is not None or end is not None:
        prices = prices.loc[start:end]

    # --------------------------------------------------
    # Plot hourly marginal prices
    # --------------------------------------------------

    plt.figure(
        figsize=(14, 6)
    )

    for bus in available_parent_buses:

        plt.plot(
            prices.index,
            prices[bus],
            label=bus,
        )

    plt.title(
        "Hourly Marginal Prices at "
        "Data Centre Parent Grid Buses"
    )

    plt.xlabel("Time")

    plt.ylabel(
        "Marginal Price (£/MWh)"
    )

    plt.grid(
        True,
        alpha=0.3,
    )

    plt.legend(
        bbox_to_anchor=(1.02, 1),
        loc="upper left",
    )

    plt.tight_layout()
    plt.show()

    # --------------------------------------------------
    # Price spread
    # --------------------------------------------------

    if plot_spread:

        spread = (
            prices.max(axis=1)
            - prices.min(axis=1)
        )

        plt.figure(
            figsize=(14, 4)
        )

        plt.plot(
            spread.index,
            spread,
            label=(
                "Max parent-bus price "
                "- Min parent-bus price"
            ),
        )

        plt.title(
            "Hourly Marginal Price Spread "
            "Across DC Parent Grid Buses"
        )

        plt.xlabel("Time")

        plt.ylabel(
            "Price Spread (£/MWh)"
        )

        plt.grid(
            True,
            alpha=0.3,
        )

        plt.legend()

        plt.tight_layout()
        plt.show()

        print(
            "\nParent-bus marginal price "
            "spread statistics:"
        )

        print(
            spread.describe()
        )

    return prices, dc_to_parent

# Example run
# parent_prices, dc_to_parent = (
#     plot_parent_bus_marginal_prices(
#         network,
#         start="2030-01-01",
#         end="2030-01-31",
#     )
# )



def plot_all_bus_marginal_prices(
    n,
    start=None,
    end=None,
    plot_spread=True,
):
    """
    Plot hourly marginal prices for all buses in the network.

    Parameters
    ----------
    n : pypsa.Network
        Solved PyPSA network.

    start : str or datetime, optional
        Start of plotting period.

    end : str or datetime, optional
        End of plotting period.

    plot_spread : bool
        If True, also plot the hourly spread between
        the maximum and minimum bus marginal prices.

    Returns
    -------
    prices : pandas.DataFrame
        Hourly marginal prices for all buses.
    """

    # -----------------------------------------------
    # Get all buses with marginal price results
    # -----------------------------------------------
    prices = n.buses_t.marginal_price[
        [
            bus
            for bus in n.buses_t.marginal_price.columns
            if "dsm" not in str(bus).lower()
            and "hvdc" not in str(bus).lower()
            and "gb" not in str(bus).lower()
            and "datacenter" not in str(bus).lower()
        ]
        ].copy()

    if start is not None or end is not None:
        prices = prices.loc[start:end]

    print(f"Number of buses plotted: {len(prices.columns)}")

    # -----------------------------------------------
    # Plot all hourly marginal prices
    # -----------------------------------------------
    plt.figure(figsize=(15, 7))

    for bus in prices.columns:
        plt.plot(
            prices.index,
            prices[bus],
            label=str(bus),
            linewidth=1,
            alpha=0.8,
        )

    plt.title(
        "Hourly Marginal Prices Across All Network Buses"
    )
    plt.xlabel("Time")
    plt.ylabel("Marginal Price (£/MWh)")

    plt.grid(True, alpha=0.3)

    # Only show legend if manageable
    if len(prices.columns) <= 30:
        plt.legend(
            bbox_to_anchor=(1.02, 1),
            loc="upper left",
            fontsize=8,
        )

    plt.tight_layout()
    plt.show()

    # -----------------------------------------------
    # Hourly price spread
    # -----------------------------------------------
    if plot_spread:

        spread = (
            prices.max(axis=1)
            - prices.min(axis=1)
        )

        plt.figure(figsize=(15, 4))

        plt.plot(
            spread.index,
            spread,
            linewidth=1.5,
            label="Maximum bus price − Minimum bus price",
        )

        plt.title(
            "Hourly Marginal Price Spread Across All Network Buses"
        )
        plt.xlabel("Time")
        plt.ylabel("Price Spread (£/MWh)")

        plt.grid(True, alpha=0.3)
        plt.legend()

        plt.tight_layout()
        plt.show()

        print("\nHourly price spread statistics:")
        print(spread.describe())

    return prices



def plot_local_marginal_prices(
        
    n,
    buses=None,
    start=None,
    end=None,
    n_sample=5,
):
    """
    Plot locational marginal prices (LMPs) for selected buses.

    Parameters
    ----------
    n : pypsa.Network
        Solved PyPSA network.

    buses : list of str, optional
        Specific buses to plot.
        If None, selects:
        - highest average LMP bus
        - lowest average LMP bus
        - additional random buses

    start : str or datetime, optional
        Start of plotting period.

    end : str or datetime, optional
        End of plotting period.

    n_sample : int
        Maximum number of buses to plot.

    Returns
    -------
    lmps : pandas.DataFrame
        Marginal-price time series used in the plot.
    """

    # --------------------------------------------------
    # Get marginal prices
    # --------------------------------------------------
    lmps = n.buses_t.marginal_price.copy()

    if start is not None or end is not None:
        lmps = lmps.loc[start:end]

    if lmps.empty:
        raise ValueError(
            "No marginal price data found in the network."
        )

    # --------------------------------------------------
    # Select buses automatically
    # --------------------------------------------------
    if buses is None:

        avg_lmp = lmps.mean(axis=0)

        # Always include highest and lowest average LMP
        sample_buses = [
            avg_lmp.idxmax(),
            avg_lmp.idxmin(),
        ]

        # Remaining candidate buses
        remaining = avg_lmp.drop(
            index=sample_buses,
            errors="ignore",
        )

        n_extra = max(
            0,
            n_sample - len(sample_buses),
        )

        if n_extra > 0 and len(remaining) > 0:

            extra_buses = (
                remaining
                .sample(
                    n=min(
                        n_extra,
                        len(remaining),
                    ),
                    random_state=42,
                )
                .index
                .tolist()
            )

            sample_buses.extend(
                extra_buses
            )

        buses = sample_buses

    else:

        # Keep only buses that actually have LMP results
        buses = [
            bus
            for bus in buses
            if bus in lmps.columns
        ]

    if len(buses) == 0:
        raise ValueError(
            "None of the selected buses have marginal-price data."
        )

    # --------------------------------------------------
    # Plot
    # --------------------------------------------------
    fig, ax = plt.subplots(
        figsize=(14, 5)
    )

    for bus in buses[:n_sample]:

        ax.plot(
            lmps.index,
            lmps[bus],
            linewidth=1.5,
            label=str(bus),
            alpha=0.7,
        )

    ax.set_ylabel(
        "LMP (£/MWh)"
    )

    ax.set_xlabel(
        "Time"
    )

    ax.set_title(
        "Locational Marginal Prices at Selected Buses"
    )

    ax.grid(
        True,
        alpha=0.3,
    )

    ax.legend(
        loc="upper right"
    )

    plt.tight_layout()
    plt.show()

    return lmps[buses[:n_sample]]


# Example run
# lmps_selected = plot_local_marginal_prices(
#     network,
#     start="2030-01-01",
#     end="2030-01-31",
# )


def calculate_link_headroom(
    n,
    carriers=("AC", "DC"),
):
    """
    Calculate hourly spare capacity / headroom on physical links.

    Returns
    -------
    headroom_mw : DataFrame
        Remaining absolute link capacity in MW.

    headroom_pct : DataFrame
        Remaining capacity as % of nominal capacity.
    """

    links = n.links.index[
        n.links.carrier.isin(carriers)
    ]

    p0 = n.links_t.p0[links]

    p_nom = n.links.loc[
        links,
        "p_nom"
    ]

    loading = (
        p0.abs()
        .divide(p_nom, axis=1)
    )

    headroom_pct = (
        1 - loading
    ) * 100

    headroom_mw = (
        p_nom
        - p0.abs()
    )

    return headroom_mw, headroom_pct

# Example run
# headroom_mw, headroom_pct = (
#     calculate_link_headroom(network)
# )

