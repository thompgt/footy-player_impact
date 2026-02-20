import csv
from understatapi import UnderstatClient


def fetch_data():
    understat = UnderstatClient()
    
    # get data for every player playing in the Premier League in 2014/25
    selected_season=2024
    team="Manchester_United"
    team_match_data = understat.team(team=team).get_match_data(season="2019")

    output_file = f"{team}_data{selected_season}.csv"

    if isinstance(team_match_data, list):
        # If it's a list of dicts, write using DictWriter
        if team_match_data and isinstance(team_match_data[0], dict):
            fieldnames = list(team_match_data[0].keys())
            with open(output_file, "w", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(f, fieldnames=fieldnames)
                writer.writeheader()
                writer.writerows(team_match_data)
        else:
            # Fallback for list of lists or primitives
            with open(output_file, "w", newline="", encoding="utf-8") as f:
                writer = csv.writer(f)
                for row in team_match_data:
                    if isinstance(row, (list, tuple)):
                        writer.writerow(row)
                    else:
                        writer.writerow([row])
    else:
        # Try DataFrame-like objects first, then fall back to iterable handling
        try:
            team_match_data.to_csv(output_file, index=False)
        except Exception:
            try:
                rows = list(team_match_data)
            except Exception:
                rows = []
            if rows and isinstance(rows[0], dict):
                fieldnames = list(rows[0].keys())
                with open(output_file, "w", newline="", encoding="utf-8") as f:
                    writer = csv.DictWriter(f, fieldnames=fieldnames)
                    writer.writeheader()
                    writer.writerows(rows)
            else:
                with open(output_file, "w", newline="", encoding="utf-8") as f:
                    writer = csv.writer(f)
                    for r in rows:
                        if isinstance(r, (list, tuple)):
                            writer.writerow(r)
                        else:
                            writer.writerow([r])

    return team_match_data
    # Get the name and id of one of the player
    player_id, player_name = team_match_data[0]["id"], team_match_data[0]["player_name"]
    # Get data for every shot this player has taken in a league match (for all seasons)
    player_shot_data = understat.player(player=player_id).get_shot_data()
    
    

if __name__ == "__main__":
    fetch_data()