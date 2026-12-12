# Referenzkopie der eneka-Routen in /srv/caddy/conf.d/jakobfohr.de.caddy
# (innerhalb des *.jakobfohr.de-Blocks). Übernehmen mit
# `docker --context hosting restart caddy` (reload greift auf Tarulo nicht).
# staging_auth = Authentik forward_auth aus 00-snippets.caddy; je Hostname gibt
# es in Authentik eine Application (eneka-staging, eneka-dashboard-staging,
# eneka-dashboard), Zugriff: authentik Admins + Gruppe eneka-users.

	# Produktion: Karte öffentlich, Dashboard nur mit Login
	@eneka host eneka.jakobfohr.de eneka-test.jakobfohr.de
	handle @eneka {
		reverse_proxy 159.195.144.120:5561
	}

	@eneka_dashboard host eneka-dashboard.jakobfohr.de
	handle @eneka_dashboard {
		import staging_auth
		reverse_proxy 159.195.144.120:5574
	}

	# Staging: alles nur mit Login
	@eneka_staging host eneka-staging.jakobfohr.de
	handle @eneka_staging {
		import staging_auth
		reverse_proxy 159.195.144.120:5571
	}

	@eneka_dashboard_staging host eneka-dashboard-staging.jakobfohr.de
	handle @eneka_dashboard_staging {
		import staging_auth
		reverse_proxy 159.195.144.120:5566
	}

	# Alte Namen der Testinstanz
	@eneka_map_test host eneka-map-test.jakobfohr.de
	handle @eneka_map_test {
		redir https://eneka-staging.jakobfohr.de{uri}
	}

	@eneka_dashboard_test host eneka-dashboard-test.jakobfohr.de
	handle @eneka_dashboard_test {
		redir https://eneka-dashboard-staging.jakobfohr.de{uri}
	}
