// Enough cities to put a plant roughly where it is when its code is a city name.
// A planner can drag any plant to the right spot; these only save the first step.
const CITIES: Record<string, [number, number]> = {
  AKRON: [41.08, -81.52], ALBANY: [42.65, -73.76], ALBUQUERQUE: [35.08, -106.65], ALLENTOWN: [40.6, -75.47],
  AMARILLO: [35.19, -101.83], ANCHORAGE: [61.22, -149.9], ASHEVILLE: [35.6, -82.55], ATLANTA: [33.75, -84.39],
  AUSTIN: [30.27, -97.74], BALTIMORE: [39.29, -76.61], BATONROUGE: [30.45, -91.19], BILLINGS: [45.78, -108.5],
  BIRMINGHAM: [33.52, -86.8], BOISE: [43.62, -116.2], BOSTON: [42.36, -71.06], BUFFALO: [42.89, -78.88],
  CANTON: [40.8, -81.38], CEDARRAPIDS: [41.98, -91.67], CHARLESTON: [32.78, -79.93], CHARLOTTE: [35.23, -80.84],
  CHATTANOOGA: [35.05, -85.31], CHICAGO: [41.88, -87.63], CINCINNATI: [39.1, -84.51], CLEVELAND: [41.5, -81.69],
  COLORADOSPRINGS: [38.83, -104.82], COLUMBIA: [34.0, -81.03], COLUMBUS: [39.96, -83.0], CORPUSCHRISTI: [27.8, -97.4],
  DALLAS: [32.78, -96.8], DAYTON: [39.76, -84.19], DENVER: [39.74, -104.99], DESMOINES: [41.59, -93.62],
  DETROIT: [42.33, -83.05], ELPASO: [31.76, -106.49], ERIE: [42.13, -80.09], EVANSVILLE: [37.97, -87.56],
  FARGO: [46.88, -96.79], FORTWAYNE: [41.08, -85.14], FORTWORTH: [32.76, -97.33], FRESNO: [36.74, -119.79],
  GRANDRAPIDS: [42.96, -85.67], GREENBAY: [44.51, -88.01], GREENSBORO: [36.07, -79.79], GREENVILLE: [34.85, -82.4],
  HARRISBURG: [40.27, -76.88], HARTFORD: [41.76, -72.67], HONOLULU: [21.31, -157.86], HOUSTON: [29.76, -95.37],
  HUNTSVILLE: [34.73, -86.59], INDIANAPOLIS: [39.77, -86.16], JACKSON: [32.3, -90.18], JACKSONVILLE: [30.33, -81.66],
  JUAREZ: [31.69, -106.42], KALAMAZOO: [42.29, -85.59], KANSASCITY: [39.1, -94.58], KNOXVILLE: [35.96, -83.92],
  LANSING: [42.73, -84.56], LAREDO: [27.51, -99.51], LASVEGAS: [36.17, -115.14], LEXINGTON: [38.04, -84.5],
  LINCOLN: [40.81, -96.68], LITTLEROCK: [34.75, -92.29], LOSANGELES: [34.05, -118.24], LOUISVILLE: [38.25, -85.76],
  LUBBOCK: [33.58, -101.86], MADISON: [43.07, -89.4], MCALLEN: [26.2, -98.23], MEMPHIS: [35.15, -90.05],
  MIAMI: [25.76, -80.19], MILWAUKEE: [43.04, -87.91], MINNEAPOLIS: [44.98, -93.27], MOBILE: [30.69, -88.04],
  MONTERREY: [25.69, -100.32], MONTGOMERY: [32.37, -86.3], NASHVILLE: [36.16, -86.78], NEWARK: [40.74, -74.17],
  NEWORLEANS: [29.95, -90.07], NEWYORK: [40.71, -74.01], NORFOLK: [36.85, -76.29], NORTHRIDGEVILLE: [41.39, -82.02],
  OKLAHOMACITY: [35.47, -97.52], OMAHA: [41.26, -95.94], ORLANDO: [28.54, -81.38], PENSACOLA: [30.42, -87.22],
  PEORIA: [40.69, -89.59], PHILADELPHIA: [39.95, -75.17], PHOENIX: [33.45, -112.07], PITTSBURGH: [40.44, -80.0],
  PORTLAND: [45.52, -122.68], PROVIDENCE: [41.82, -71.41], RALEIGH: [35.78, -78.64], RENO: [39.53, -119.81],
  REYNOSA: [26.09, -98.28], RICHMOND: [37.54, -77.44], ROCHESTER: [43.16, -77.61], ROCKFORD: [42.27, -89.09],
  ROCKHILL: [34.92, -81.03], SACRAMENTO: [38.58, -121.49], SALTLAKECITY: [40.76, -111.89], SANANTONIO: [29.42, -98.49],
  SANDIEGO: [32.72, -117.16], SANFRANCISCO: [37.77, -122.42], SANJOSE: [37.34, -121.89], SAVANNAH: [32.08, -81.09],
  SEATTLE: [47.61, -122.33], SHREVEPORT: [32.53, -93.75], SIOUXFALLS: [43.55, -96.73], SOUTHBEND: [41.68, -86.25],
  SPOKANE: [47.66, -117.43], STLOUIS: [38.63, -90.2], SYRACUSE: [43.05, -76.15], TALLAHASSEE: [30.44, -84.28],
  TAMPA: [27.95, -82.46], TIJUANA: [32.51, -117.04], TOLEDO: [41.65, -83.54], TOPEKA: [39.05, -95.68],
  TORONTO: [43.65, -79.38], TUCSON: [32.22, -110.97], TULSA: [36.15, -95.99], WASHINGTON: [38.91, -77.04],
  WICHITA: [37.69, -97.34], YOUNGSTOWN: [41.1, -80.65],
};

/** Where a plant probably is, going by its code ("MADISON", "Rock Hill", "DENVER-2"). */
export function guessLocation(code: string): { lat: number; lon: number } | null {
  const key = code.toUpperCase().replace(/[^A-Z]/g, '');
  if (key.length < 4) return null;
  const hit = CITIES[key] ?? Object.entries(CITIES).find(([name]) => name.length >= 5 && key.startsWith(name))?.[1];
  return hit ? { lat: hit[0], lon: hit[1] } : null;
}
