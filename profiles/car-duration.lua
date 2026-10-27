-- Load the matching OSRM distribution's complete car profile and helpers.
-- Docker supplies /opt; native installations set OSRM_PROFILE_DIR.
local directory = os.getenv('OSRM_PROFILE_DIR') or '/opt'
package.path = directory .. '/?.lua;' .. package.path
local car = dofile(directory .. '/car.lua')

local car_setup = car.setup
function setup()
    local profile = car_setup()
    profile.properties.weight_name = 'duration'
    -- Duration weighting does not apply the stock restricted-road preference.
    -- Exclude restricted roads entirely so they cannot become through shortcuts.
    profile.restricted_access_tag_list = Set {}
    profile.access_tag_blacklist['unknown'] = true
    profile.access_tag_whitelist['hov'] = nil
    profile.access_tag_blacklist['hov'] = true
    return profile
end

local car_process_way = car.process_way
function process_way(profile, way, result, relations)
    local route = way:get_value_by_key('route')
    if route == 'ferry' or route == 'shuttle_train' then return end
    if way:get_value_by_key('hov') == 'designated' then return end
    car_process_way(profile, way, result, relations)
end

-- API v4 loads callbacks from this returned table, not from global functions.
car.setup = setup
car.process_way = process_way
return car
